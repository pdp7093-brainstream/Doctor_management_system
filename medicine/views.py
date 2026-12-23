from django.shortcuts import render, redirect, get_object_or_404
from doctor import hashid as _hashid
from django.views import View
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse, HttpResponseNotAllowed
from django.db.models import Q, Exists, OuterRef, Subquery, Count, F, Max
from .models import *
from . import doses
from .forms import DoseSettingsForm, PackValidationError, pack_values
from django.core.paginator import Paginator
from django.db import models as db_models
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from doctor.mixins import StaffRequiredMixin, has_staff_access
from django.utils import timezone
from decimal import Decimal
import hashlib
from io import BytesIO
from .services.medicine_importer import (
    MissingRequiredHeaders,
    generate_error_excel,
    generate_sample_excel,
    import_medicine_rows,
    import_names_only_rows,
    parse_medicine_excel,
    parse_names_only_excel,
)


def variant_price_error(cost_prices, selling_prices, free_samples, powers):
    errors = variant_price_errors(cost_prices, selling_prices, free_samples, powers)
    return next((message for row_errors in errors.values() for message in row_errors.values()), None)


def variant_price_errors(cost_prices, selling_prices, free_samples, powers):
    errors = {}
    for index, power in enumerate(powers):
        if not power.strip():
            continue
        try:
            cost = Decimal(cost_prices[index])
            selling = Decimal(selling_prices[index])
        except (IndexError, ArithmeticError, ValueError):
            errors[index] = {"cost_price": "Enter valid cost and selling prices."}
            continue
        if not cost.is_finite() or not selling.is_finite():
            errors[index] = {"cost_price": "Enter valid cost and selling prices."}
            continue
        is_free_sample = str(index) in free_samples
        if selling <= 0 or (not is_free_sample and selling < cost):
            errors[index] = {"selling_price": "Selling price must be greater than zero and, unless marked Free / sample, must not be less than cost price."}
    return errors


def _blank_variant_form_row():
    return {
        "pk": "", "power": "", "cost_price": "", "selling_price": "",
        "unit": "piece", "total_strips": "", "stock": "0",
        "unit_per_strip": "", "low_stock_alert": "10", "mfg_date": "",
        "exp_date": "", "pack_size": "", "pack_unit": "",
        "free_sample": False, "errors": {},
    }


def _model_variant_form_row(variant):
    return {
        "pk": variant.pk, "power": variant.power, "cost_price": variant.cost_price,
        "selling_price": variant.selling_price, "unit": variant.unit,
        "total_strips": variant.stock_breakdown["strips"] if variant.unit_per_strip else variant.stock,
        "stock": variant.stock, "unit_per_strip": variant.unit_per_strip or "",
        "low_stock_alert": variant.low_stock_alert,
        "mfg_date": variant.mfg_date.isoformat() if variant.mfg_date else "",
        "exp_date": variant.exp_date.isoformat() if variant.exp_date else "",
        "pack_size": variant.pack_size or "", "pack_unit": variant.pack_unit,
        "free_sample": False, "errors": {},
    }


def _posted_variant_form_rows(post, errors=None):
    field_names = (
        "variant_id[]", "power[]", "cost_price[]", "selling_price[]", "unit[]",
        "total_strips[]", "stock[]", "unit_per_strip[]", "low_stock_alert[]",
        "mfg_date[]", "exp_date[]", "pack_size[]", "pack_unit[]",
    )
    count = max((len(post.getlist(name)) for name in field_names), default=0) or 1
    free_samples = set(post.getlist("free_sample[]"))
    rows = []
    for index in range(count):
        row = _blank_variant_form_row()
        for key, field in (
            ("pk", "variant_id[]"), ("power", "power[]"), ("cost_price", "cost_price[]"),
            ("selling_price", "selling_price[]"), ("unit", "unit[]"),
            ("total_strips", "total_strips[]"), ("stock", "stock[]"),
            ("unit_per_strip", "unit_per_strip[]"), ("low_stock_alert", "low_stock_alert[]"),
            ("mfg_date", "mfg_date[]"), ("exp_date", "exp_date[]"),
            ("pack_size", "pack_size[]"), ("pack_unit", "pack_unit[]"),
        ):
            values = post.getlist(field)
            if index < len(values):
                row[key] = values[index]
        row["free_sample"] = str(index) in free_samples
        row["errors"] = (errors or {}).get(index, {})
        rows.append(row)
    return rows


def _medicine_form_values(request, medicine=None):
    posted = request.method == "POST"
    def value(field, default=""):
        return request.POST.get(field, "") if posted else (getattr(medicine, field, default) if medicine else default)

    medicine_type = (
        request.POST.get("medicine_type", "")
        if posted else str(medicine.medicine_type_id or "") if medicine else ""
    )
    type_name = ""
    if medicine_type:
        try:
            type_id = int(medicine_type)
            type_name = MedicineType.objects.filter(pk=type_id).values_list("name", flat=True).first() or ""
        except (TypeError, ValueError):
            pass
    return {
        "name": value("name"), "short_name": value("short_name"),
        "medicine_type": medicine_type, "medicine_type_label": type_name,
        "company": value("company"), "description": value("description"),
        "is_active": request.POST.get("is_active") == "on" if posted else (medicine.is_active if medicine else True),
    }

class ManageMedicineView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request):
        search = request.GET.get("search", "").strip()
        selected_type = request.GET.get("type", "").strip()
        if selected_type:
            try:
                selected_type = str(int(selected_type))
            except ValueError:
                selected_type = ""
            if selected_type and not MedicineType.objects.filter(pk=selected_type).exists():
                selected_type = ""
        selected_company = request.GET.get("company", "").strip()
        selected_pack = request.GET.get("pack", "").strip()
        if selected_pack not in {"complete", "incomplete", "missing"}:
            selected_pack = ""
        selected_stock = request.GET.get("stock", "").strip()
        if selected_stock not in {"in_stock", "low", "out"}:
            selected_stock = ""
        selected_status = request.GET.get("status", "").strip()
        if selected_status not in {"active", "inactive"}:
            selected_status = ""
        selected_stock_tab = request.GET.get("stock_tab", "").strip()
        if selected_stock_tab not in {"low", "out", "noprice"}:
            selected_stock_tab = ""

        medicines_list = (
            Medicine.objects.select_related("medicine_type")
            .prefetch_related("variants")
            .annotate(variant_count=Count("variants", distinct=True))
            .all()
            .order_by("-created_at")
        )
        if search:
            medicines_list = medicines_list.filter(
                Q(name__icontains=search)
                | Q(short_name__icontains=search)
                | Q(company__icontains=search)
                | Q(medicine_type__name__icontains=search)
            ).distinct()
        low_stock_medicines = MedicineVariant.objects.filter(
            medicine_id=OuterRef("pk"),
            medicine__is_active=True,
            stock__lte=F("low_stock_alert"),
        )
        out_of_stock_medicines = MedicineVariant.objects.filter(
            medicine_id=OuterRef("pk"), medicine__is_active=True, stock=0
        )
        if selected_stock_tab == "low":
            medicines_list = medicines_list.filter(is_active=True).filter(Exists(low_stock_medicines))
        elif selected_stock_tab == "out":
            medicines_list = medicines_list.filter(is_active=True).filter(Exists(out_of_stock_medicines))
        elif selected_stock_tab == "noprice":
            medicines_list = medicines_list.filter(variant_count=0)
        if selected_type:
            medicines_list = medicines_list.filter(medicine_type_id=selected_type)
        if selected_company:
            medicines_list = medicines_list.filter(company=selected_company)
        if selected_pack == "complete":
            medicines_list = medicines_list.filter(variant_count__gt=0)
        elif selected_pack == "incomplete":
            medicines_list = medicines_list.filter(variant_count=0)
        elif selected_pack == "missing":
            medicines_list = medicines_list.filter(Exists(
                MedicineVariant.objects.filter(medicine_id=OuterRef("pk")).filter(
                    Q(pack_size__isnull=True) | Q(pack_unit="")
                )
            ))
        if selected_stock == "in_stock":
            medicines_list = medicines_list.filter(Exists(
                MedicineVariant.objects.filter(
                    medicine_id=OuterRef("pk"), stock__gt=F("low_stock_alert")
                )
            ))
        elif selected_stock == "low":
            medicines_list = medicines_list.filter(Exists(
                MedicineVariant.objects.filter(
                    medicine_id=OuterRef("pk"),
                    stock__gt=0,
                    stock__lte=F("low_stock_alert"),
                )
            ))
        elif selected_stock == "out":
            variants = MedicineVariant.objects.filter(medicine_id=OuterRef("pk"))
            medicines_list = medicines_list.filter(
                Exists(variants),
                ~Exists(variants.filter(stock__gt=0)),
            )
        if selected_status:
            medicines_list = medicines_list.filter(is_active=(selected_status == "active"))

        paginator = Paginator(medicines_list, 20)
        page_number = request.GET.get("page")
        medicines = paginator.get_page(page_number)
        companies = (
            Medicine.objects.exclude(company="")
            .order_by("company")
            .values_list("company", flat=True)
            .distinct()
        )
        medicine_types = MedicineType.objects.annotate(
            medicine_count=Count("medicines", distinct=True)
        ).order_by("sort_order", "name")
        type_name = MedicineType.objects.filter(pk=selected_type).values_list("name", flat=True).first() if selected_type else ""
        stock_labels = {"in_stock": "In stock", "low": "Low", "out": "Out"}
        tab_labels = {"low": "Low stock", "out": "Out of stock", "noprice": "No price"}
        chip_values = [
            ("search", search, "Search: " + search),
            ("stock_tab", selected_stock_tab, "Tab: " + tab_labels.get(selected_stock_tab, "")),
            ("type", selected_type, "Type: " + type_name),
            ("company", selected_company, "Company: " + selected_company),
            ("pack", selected_pack, "Missing pack size" if selected_pack == "missing" else "Pack & price: " + selected_pack.title()),
            ("stock", selected_stock, "Stock: " + stock_labels.get(selected_stock, "")),
            ("status", selected_status, "Status: " + selected_status.title()),
        ]
        filter_chips = []
        for key, value, label in chip_values:
            if value:
                params = request.GET.copy()
                params.pop(key, None)
                params.pop("page", None)
                query = params.urlencode()
                filter_chips.append({
                    "label": label,
                    "url": "?" + query if query else request.path,
                })
        pagination_params = request.GET.copy()
        pagination_params.pop("page", None)
        pagination_params.pop("stock_tab", None)
        stock_tab_urls = {}
        for tab_value in ("", "low", "out", "noprice"):
            tab_params = request.GET.copy()
            tab_params.pop("page", None)
            tab_params.pop("stock_tab", None)
            if tab_value:
                tab_params["stock_tab"] = tab_value
            query = tab_params.urlencode()
            stock_tab_urls[tab_value or "all"] = "?" + query if query else request.path
        medicine_counts = Medicine.objects.annotate(variant_count=Count("variants", distinct=True))
        active_medicine_counts = medicine_counts.filter(is_active=True)
        tab_counts = {
            "all": Medicine.objects.count(),
            "low": active_medicine_counts.filter(Exists(low_stock_medicines)).count(),
            "out": active_medicine_counts.filter(Exists(out_of_stock_medicines)).count(),
            "noprice": medicine_counts.filter(variant_count=0).count(),
        }
        return render(
            request,
            "medicine/manage_medicine.html",
            {
                "medicines": medicines,
                "search": search,
                "medicine_types": medicine_types,
                "companies": companies,
                "selected_type": selected_type,
                "selected_company": selected_company,
                "selected_pack": selected_pack,
                "selected_stock": selected_stock,
                "selected_status": selected_status,
                "selected_stock_tab": selected_stock_tab,
                "medicine_tab_counts": tab_counts,
                "stock_tab_urls": stock_tab_urls,
                "active_filter_count": len(filter_chips),
                "filter_chips": filter_chips,
                "clear_filters_url": request.path,
                "pagination_query": pagination_params.urlencode(),
            },
        )


class AddMedicineView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def _render_form(self, request, form_errors=None, variant_errors=None):
        medicine_types = MedicineType.objects.filter(is_active=True).order_by("sort_order", "name")
        variant_rows = (
            _posted_variant_form_rows(request.POST, variant_errors)
            if request.method == "POST" else [_blank_variant_form_row()]
        )
        return render(request, "medicine/add_medicine1.html", {
            "medicine_types": medicine_types,
            "pack_units": doses.PACK_UNITS,
            "unit_choices": MedicineVariant.UNIT_CHOICES,
            "form_values": _medicine_form_values(request),
            "form_errors": form_errors or {},
            "variant_rows": variant_rows,
        })

    def get(self, request):
        return self._render_form(request)

    def post(self, request):
        name = request.POST.get("name", "").strip()
        short_name = request.POST.get("short_name", "").strip()
        form_errors = {}
        if not name:
            form_errors["name"] = "Enter a medicine name."
        if not short_name:
            form_errors["short_name"] = "Enter a short name."
        elif Medicine.objects.filter(short_name__iexact=short_name).exists():
            form_errors["short_name"] = f"A medicine with short name '{short_name}' already exists."
        med_type_id = request.POST.get("medicine_type", "")
        try:
            med_type = MedicineType.objects.filter(pk=int(med_type_id)).first() if med_type_id else None
        except (TypeError, ValueError):
            med_type = None
        if not med_type:
            form_errors["medicine_type"] = "Select a medicine type."
        company = request.POST.get("company", "").strip()
        description = request.POST.get("description", "").strip()
        is_active = request.POST.get("is_active") == "on"

        powers = request.POST.getlist("power[]")
        cost_prices = request.POST.getlist("cost_price[]")
        selling_prices = request.POST.getlist("selling_price[]")
        free_samples = request.POST.getlist("free_sample[]")
        variant_errors = variant_price_errors(cost_prices, selling_prices, free_samples, powers)
        if form_errors or variant_errors:
            return self._render_form(request, form_errors, variant_errors)

        try:
            packs = pack_values(request.POST, len(powers))
        except PackValidationError as exc:
            return self._render_form(request, form_errors, {exc.index: {exc.field: str(exc)}})

        medicine = Medicine.objects.create(
            name=name,
            short_name=short_name,
            medicine_type=med_type,
            company=company,
            description=description,
            is_active=is_active,
        )
        stocks = request.POST.getlist("stock[]")  # JS-computed hidden field
        total_strips_list = request.POST.getlist(
            "total_strips[]"
        )  # UI-only convenience field
        units = request.POST.getlist("unit[]")
        unit_per_strips = request.POST.getlist("unit_per_strip[]")
        low_alerts = request.POST.getlist("low_stock_alert[]")
        mfg_dates = request.POST.getlist("mfg_date[]")
        exp_dates = request.POST.getlist("exp_date[]")

        for i, power in enumerate(powers):
            if not power.strip():
                continue

            ups_raw = (
                unit_per_strips[i]
                if i < len(unit_per_strips) and unit_per_strips[i]
                else None
            )
            ups = int(ups_raw) if ups_raw else 0

            # Prefer JS-calculated stock; fall back to server-side calculation from strips
            stock_raw = stocks[i] if i < len(stocks) and stocks[i] else "0"
            computed_stock = int(stock_raw) if stock_raw else 0
            if computed_stock == 0 and ups > 0:
                ts_raw = (
                    total_strips_list[i]
                    if i < len(total_strips_list) and total_strips_list[i]
                    else "0"
                )
                computed_stock = int(ts_raw) * ups

            MedicineVariant.objects.create(
                medicine=medicine,
                power=power.strip(),
                **packs[i],
                cost_price=cost_prices[i] if i < len(cost_prices) else 0,
                selling_price=selling_prices[i] if i < len(selling_prices) else 0,
                stock=computed_stock,
                unit=units[i] if i < len(units) else "piece",
                unit_per_strip=ups if ups > 0 else None,
                low_stock_alert=low_alerts[i] if i < len(low_alerts) else 10,
                mfg_date=mfg_dates[i] if i < len(mfg_dates) and mfg_dates[i] else None,
                exp_date=exp_dates[i] if i < len(exp_dates) and exp_dates[i] else None,
            )

        return redirect("medicine:manage_medicine")


class DeleteMedicineView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"
    def post(self, request, hid):
        try:
            pk = _hashid.decode_hash(hid)
        except Exception:
            return get_object_or_404(Medicine, id=0)

        medicine = get_object_or_404(Medicine, pk=pk)
        medicine.delete()
        return redirect("medicine:manage_medicine")


class EditMedicineView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def _render_form(self, request, medicine, form_errors=None, variant_errors=None):
        form_values = _medicine_form_values(request, medicine)
        if request.method == "POST":
            variant_rows = _posted_variant_form_rows(request.POST, variant_errors)
        else:
            variant_rows = [_model_variant_form_row(variant) for variant in medicine.variants.all()]
            if not variant_rows:
                variant_rows = [_blank_variant_form_row()]
        selected_type_id = form_values["medicine_type"]
        selected_type_id = medicine.medicine_type_id
        try:
            if selected_type_id:
                selected_type_id = int(selected_type_id)
        except (TypeError, ValueError):
            selected_type_id = None
        types = MedicineType.objects.filter(
            Q(is_active=True) | Q(pk=medicine.medicine_type_id) | Q(pk=selected_type_id)
        ).distinct().order_by("sort_order", "name")
        return render(request, "medicine/edit_medicine.html", {
            "medicine": medicine,
            "medicine_types": types,
            "pack_units": doses.PACK_UNITS,
            "unit_choices": MedicineVariant.UNIT_CHOICES,
            "form_values": form_values,
            "form_errors": form_errors or {},
            "variant_rows": variant_rows,
        })

    def get(self, request, hid):
        try:
            pk = _hashid.decode_hash(hid)
        except Exception:
            return get_object_or_404(Medicine, id=0)

        medicine = get_object_or_404(Medicine.objects.select_related("medicine_type"), pk=pk)
        return self._render_form(request, medicine)
    def post(self, request, hid):
        try:
            pk = _hashid.decode_hash(hid)
        except Exception:
            return get_object_or_404(Medicine, id=0)

        medicine = get_object_or_404(Medicine, pk=pk)
        
        short_name = request.POST.get("short_name", "").strip()
        form_errors = {}
        if not request.POST.get("name", "").strip():
            form_errors["name"] = "Enter a medicine name."
        if not short_name:
            form_errors["short_name"] = "Enter a short name."
        elif Medicine.objects.filter(short_name__iexact=short_name).exclude(pk=medicine.pk).exists():
            form_errors["short_name"] = f"A medicine with short name '{short_name}' already exists."

        med_type_id = request.POST.get("medicine_type", "")
        try:
            med_type = MedicineType.objects.filter(pk=int(med_type_id)).first() if med_type_id else None
        except (TypeError, ValueError):
            med_type = None
        if not med_type:
            form_errors["medicine_type"] = "Select a medicine type."

        variant_ids = request.POST.getlist("variant_id[]")
        powers = request.POST.getlist("power[]")
        cost_prices = request.POST.getlist("cost_price[]")
        selling_prices = request.POST.getlist("selling_price[]")
        free_samples = request.POST.getlist("free_sample[]")
        variant_errors = variant_price_errors(cost_prices, selling_prices, free_samples, powers)
        if form_errors or variant_errors:
            return self._render_form(request, medicine, form_errors, variant_errors)

        try:
            packs = pack_values(request.POST, len(powers))
        except PackValidationError as exc:
            return self._render_form(request, medicine, form_errors, {exc.index: {exc.field: str(exc)}})

        medicine.name = request.POST.get("name", "").strip()
        medicine.short_name = short_name
        medicine.medicine_type = med_type
        medicine.company = request.POST.get("company", "").strip()
        medicine.description = request.POST.get("description", "").strip()
        medicine.is_active = request.POST.get("is_active") == "on"
        medicine.save()

        kept_ids = request.POST.getlist("variant_id[]")
        medicine.variants.exclude(pk__in=[i for i in kept_ids if i]).delete()

        stocks = request.POST.getlist("stock[]")  # JS-computed hidden field
        total_strips_list = request.POST.getlist(
            "total_strips[]"
        )  # UI-only convenience field
        units = request.POST.getlist("unit[]")
        unit_per_strips = request.POST.getlist("unit_per_strip[]")
        low_alerts = request.POST.getlist("low_stock_alert[]")
        mfg_dates = request.POST.getlist("mfg_date[]")
        exp_dates = request.POST.getlist("exp_date[]")

        for i, vid in enumerate(variant_ids):
            ups_raw = (
                unit_per_strips[i]
                if i < len(unit_per_strips) and unit_per_strips[i]
                else None
            )
            ups = int(ups_raw) if ups_raw else 0

            # Prefer JS-calculated stock; fall back to server-side calculation from strips
            stock_raw = stocks[i] if i < len(stocks) and stocks[i] else "0"
            computed_stock = int(stock_raw) if stock_raw else 0
            if computed_stock == 0 and ups > 0:
                ts_raw = (
                    total_strips_list[i]
                    if i < len(total_strips_list) and total_strips_list[i]
                    else "0"
                )
                computed_stock = int(ts_raw) * ups

            if vid:
                try:
                    variant = MedicineVariant.objects.get(pk=vid, medicine=medicine)
                    variant.power = powers[i].strip()
                    for field, value in packs[i].items():
                        setattr(variant, field, value)
                    variant.cost_price = cost_prices[i]
                    variant.selling_price = selling_prices[i]
                    variant.stock = computed_stock
                    variant.unit = units[i]
                    variant.unit_per_strip = ups if ups > 0 else None
                    variant.low_stock_alert = low_alerts[i]
                    variant.mfg_date = mfg_dates[i] if mfg_dates[i] else None
                    variant.exp_date = exp_dates[i] if exp_dates[i] else None
                    variant.save()
                except MedicineVariant.DoesNotExist:
                    pass
            else:
                if powers[i].strip():
                    MedicineVariant.objects.create(
                        medicine=medicine,
                        power=powers[i].strip(),
                        **packs[i],
                        cost_price=cost_prices[i],
                        selling_price=selling_prices[i],
                        stock=computed_stock,
                        unit=units[i],
                        unit_per_strip=ups if ups > 0 else None,
                        low_stock_alert=low_alerts[i],
                        mfg_date=mfg_dates[i] if mfg_dates[i] else None,
                        exp_date=exp_dates[i] if exp_dates[i] else None,
                    )

        return redirect("medicine:manage_medicine")


class MedicineSearchView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request):
        query = request.GET.get("q", "").strip()

        if len(query) < 2:
            return JsonResponse({"medicines": []})

        medicines = (
            Medicine.objects.select_related("medicine_type")
            .filter(
                Q(name__icontains=query)
                | Q(short_name__icontains=query)
                | Q(company__icontains=query)
                | Q(medicine_type__name__icontains=query)
            )
            .prefetch_related("variants")
            .filter(is_active=True)[:10]
        )

        data = []
        for med in medicines:
            variants = [
                {
                    "id": v.id,
                    "power": v.power,
                    "price": str(v.selling_price),  # ← use selling_price
                    "stock": v.stock,
                    "is_low_stock": v.is_low_stock,
                    "is_expired": v.is_expired,
                }
                for v in med.variants.all()
            ]
            data.append(
                {
                    "id": med.id,
                    "name": med.name,
                    "short_name": med.short_name,
                    "type": med.medicine_type.name if med.medicine_type else "—",
                    "company": med.company,
                    "variants": variants,
                }
            )

        return JsonResponse({"medicines": data})


@login_required(login_url="doctor:login")
def search_medicine(request):
    query = request.GET.get("q", "").strip()

    if request.GET.get("grouped") == "1":
        medicine_filter = Q(is_active=True)
        if query:
            medicine_filter &= (
                Q(name__icontains=query)
                | Q(short_name__icontains=query)
                | Q(company__icontains=query)
                | Q(medicine_type__name__icontains=query)
            )
        medicines = (
            Medicine.objects.select_related('medicine_type')
            .prefetch_related('variants')
            .filter(medicine_filter)
            .order_by('name')[:50]
        )
        data = []
        for medicine in medicines:
            variants = [
                {
                    'id': variant.id,
                    'dose': doses.dose_config(variant),
                    'power': variant.power,
                    'price': str(variant.selling_price),
                    'stock': variant.stock,
                    'is_low_stock': variant.is_low_stock,
                    'is_expired': variant.is_expired,
                }
                for variant in medicine.variants.all()
            ]
            data.append({
                'id': medicine.id,
                'name': medicine.name,
                'short_name': medicine.short_name,
                'type': medicine.medicine_type.name if medicine.medicine_type else '—',
                'company': medicine.company,
                'variants': variants,
                'price_not_set': not variants,
            })
        return JsonResponse({'medicines': data})

    if not query:
        variants = (
            MedicineVariant.objects.select_related("medicine", "medicine__medicine_type")
            .filter(medicine__is_active=True)
            .order_by("medicine__name", "power")[:50]
        )
    else:
        variants = (
            MedicineVariant.objects.select_related("medicine", "medicine__medicine_type")
            .filter(
                Q(medicine__name__icontains=query)
                | Q(medicine__short_name__icontains=query)
                | Q(medicine__company__icontains=query)
                | Q(medicine__medicine_type__name__icontains=query),
                medicine__is_active=True,
            )
            .order_by("medicine__name", "power")[:50]
        )

    data = [
        {
            "id": variant.id,
            "name": variant.medicine.name,
            "short_name": variant.medicine.short_name,
            "company": variant.medicine.company,
            "power": variant.power,
        }
        for variant in variants
    ]

    if request.GET.get("grouped") == "1":
        grouped = {}
        for variant in variants:
            medicine = variant.medicine
            grouped.setdefault(
                medicine.id,
                {
                    "id": medicine.id,
                    "name": medicine.name,
                    "short_name": medicine.short_name,
                    "type": medicine.medicine_type.name if medicine.medicine_type else "—",
                    "company": medicine.company,
                    "variants": [],
                },
            )["variants"].append(
                {
                    "id": variant.id,
                    "power": variant.power,
                    "price": str(variant.selling_price),
                    "stock": variant.stock,
                    "is_low_stock": variant.is_low_stock,
                    "is_expired": variant.is_expired,
                }
            )
        return JsonResponse({"medicines": list(grouped.values())})

    return JsonResponse(data, safe=False)


class LowStockView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request):
        pending_order_items = PurchaseItem.objects.filter(
            medicine_variant=OuterRef("pk"),
            purchase__status="ordered",
        ).order_by("-purchase_id")

        low_stock_variants = (
            MedicineVariant.objects.filter(
                stock__lte=db_models.F("low_stock_alert"),
                medicine__is_active=True
            )
            .annotate(
                is_ordered=Exists(pending_order_items),
                pending_purchase_id=Subquery(
                    pending_order_items.values("purchase_id")[:1]
                ),
                stock_ratio=db_models.Case(
                    db_models.When(
                        low_stock_alert__gt=0,
                        then=db_models.ExpressionWrapper(
                            db_models.F("stock") * 1.0 / db_models.F("low_stock_alert"),
                            output_field=db_models.FloatField(),
                        ),
                    ),
                    default=db_models.Value(0.0),
                    output_field=db_models.FloatField(),
                ),
            )
            .select_related("medicine")
            .order_by(db_models.Case(
                db_models.When(stock=0, then=db_models.Value(0)),
                default=db_models.Value(1),
                output_field=db_models.IntegerField(),
            ), "stock_ratio")
        )

        low_stock_variants = list(low_stock_variants)
        for variant in low_stock_variants:
            variant.stock_bar_pct = min(variant.stock_ratio * 100, 100)

        out_of_stock_count = sum(variant.stock == 0 for variant in low_stock_variants)

        return render(
            request,
            "medicine/low_stock.html",
            {
                "variants": low_stock_variants,
                "count": len(low_stock_variants),
                "out_of_stock_count": out_of_stock_count,
            },
        )

@login_required(login_url='doctor:login')
def low_stock_count(request):
    if not has_staff_access(request.user):
        return HttpResponseForbidden()
    # Fixed: 'low_stock_alerts' changed to 'low_stock_alert'
    count = MedicineVariant.objects.filter(
        stock__lte=db_models.F("low_stock_alert"), medicine__is_active=True
    ).count()
    return JsonResponse({"count": count})


@login_required(login_url='doctor:login')
def low_stock_list(request):
    if not has_staff_access(request.user):
        return HttpResponseForbidden()
    # Base queryset
    base_query = MedicineVariant.objects.filter(
        stock__lte=db_models.F("low_stock_alert"), medicine__is_active=True
    )

    # Get total count for the whole system
    total_count = base_query.count()

    variants = base_query.select_related("medicine").order_by("stock")[:10]

    data = [
        {
            "name": v.medicine.name,
            "power": v.power,
            "stock": v.stock,
            "low_alert": v.low_stock_alert,
            "is_out": v.stock == 0,
        }
        for v in variants
    ]

    return JsonResponse(
        {"alerts": data, "count": total_count}  # Now returns the true total
    )


class VendorListView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request):
        vendors = Vendor.objects.annotate(
            purchase_count=Count("purchase", distinct=True),
            last_purchase_date=Max("purchase__date"),
        ).order_by("name")
        return render(request, "medicine/vendor_list.html", {"vendors": vendors})


class AddVendorView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request):
        return render(request, "medicine/add_vendor.html")

    def post(self, request):
        name = request.POST.get("name", "").strip()
        phone = request.POST.get("phone", "").strip()
        email = request.POST.get("email", "").strip()
        address = request.POST.get("address", "").strip()

        Vendor.objects.create(
            name=name,
            phone=phone,
            email=email,
            address=address,
        )
        messages.success(request, f'Vendor "{name}" added successfully!')
        return redirect("medicine:vendor_list")


class EditVendorView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"
    def get(self, request, hid):
        try:
            pk = _hashid.decode_hash(hid)
        except Exception:
            return get_object_or_404(Vendor, id=0)

        vendor = get_object_or_404(Vendor, pk=pk)
        return render(request, "medicine/edit_vendor.html", {"vendor": vendor})
    def post(self, request, hid):
        try:
            pk = _hashid.decode_hash(hid)
        except Exception:
            return get_object_or_404(Vendor, id=0)

        vendor = get_object_or_404(Vendor, pk=pk)
        vendor.name = request.POST.get("name", "").strip()
        vendor.phone = request.POST.get("phone", "").strip()
        vendor.email = request.POST.get("email", "").strip()
        vendor.address = request.POST.get("address", "").strip()
        vendor.save()

        messages.success(request, f'Vendor "{vendor.name}" updated!')
        return redirect("medicine:vendor_list")


class DeleteVendorView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"
    def post(self, request, hid):
        try:
            pk = _hashid.decode_hash(hid)
        except Exception:
            return get_object_or_404(Vendor, id=0)

        vendor = get_object_or_404(Vendor, pk=pk)
        name = vendor.name
        vendor.delete()
        messages.success(request, f'Vendor "{name}" deleted!')
        return redirect("medicine:vendor_list")


# Purchase Views
class PurchaseListView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request):
        search = request.GET.get("search", "").strip()
        purchase_date = request.GET.get("purchase_date", "").strip()
        status = request.GET.get("status", "all").strip()

        purchases = Purchase.objects.select_related("vendor").prefetch_related(
            "items__medicine_variant__medicine"
        )

        if search:
            purchases = purchases.filter(
                Q(vendor__name__icontains=search)
                | Q(items__medicine_variant__medicine__name__icontains=search)
                | Q(items__medicine_variant__medicine__short_name__icontains=search)
                | Q(items__medicine_variant__medicine__company__icontains=search)
            )

        if purchase_date:
            purchases = purchases.filter(date=purchase_date)

        if status and status != "all":
            purchases = purchases.filter(status=status)

        purchases = purchases.distinct().order_by("-date", "-id")
        filtered_purchase_ids = purchases.values("pk")

        stats = Purchase.objects.filter(pk__in=filtered_purchase_ids).aggregate(
            total_spending=db_models.Sum("total_amount"),
            total_purchases=db_models.Count("id"),
        )
        today = timezone.localdate()
        month_spending = Purchase.objects.filter(
            date__year=today.year, date__month=today.month
        ).aggregate(total=db_models.Sum("total_amount"))["total"] or 0
        all_purchases_exist = Purchase.objects.exists()

        def indian_amount(value):
            rounded = str(int(round(float(value or 0))))
            if len(rounded) <= 3:
                return rounded
            head = rounded[:-3]
            groups = []
            while head:
                groups.insert(0, head[-2:])
                head = head[:-2]
            return ",".join(groups + [rounded[-3:]])

        paginator = Paginator(purchases, 20)
        page_number = request.GET.get("page")
        page_obj = paginator.get_page(page_number)

        context = {
            "purchases": page_obj,
            "page_obj": page_obj,
            "search": search,
            "purchase_date": purchase_date,
            "status": status,
            "total_purchases": stats["total_purchases"] or 0,
            "total_spending": indian_amount(stats["total_spending"]),
            "total_spending_value": stats["total_spending"] or 0,
            "month_spending": indian_amount(month_spending),
            "month_spending_value": month_spending,
            "all_purchases_exist": all_purchases_exist,
        }

        return render(request, "medicine/purchase_list.html", context)


class DeletePurchaseView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"
    def post(self, request, hid):
        try:
            pk = _hashid.decode_hash(hid)
        except Exception:
            return get_object_or_404(Purchase, id=0)

        purchase = get_object_or_404(Purchase, pk=pk)
        purchase.delete()
        messages.success(request, "Purchase deleted successfully.")
        return redirect("medicine:purchase_list")


class AddPurchaseView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request):

        vendors = Vendor.objects.all().order_by("name")

        preselected_variant = None
        variant_id = request.GET.get("variant")

        if variant_id:
            try:
                preselected_variant = MedicineVariant.objects.select_related(
                    "medicine"
                ).get(pk=variant_id)

            except MedicineVariant.DoesNotExist:
                pass

            else:
                pending_purchase = (
                    Purchase.objects.filter(
                        items__medicine_variant=preselected_variant,status="ordered",
                    ).order_by("-id").first()
                )

                if pending_purchase:
                    messages.warning(
                        request,
                        f"{preselected_variant.medicine.name} already has a pending order.",
                    )

                    return redirect("medicine:purchase_detail",hid=_hashid.encode_id(pending_purchase.pk))

        return render(request,"medicine/add_purchase.html",{
                "vendors": vendors,
                "preselected_variant": preselected_variant,
            },
        )

    def post(self, request):

        vendor_id = request.POST.get("vendor")
        vendor = get_object_or_404(Vendor, pk=vendor_id)

        variant_ids = request.POST.getlist("variant_id[]")
        qty_strips_list = request.POST.getlist("quantity_strips[]")
        ups_list = request.POST.getlist("unit_per_strip[]")

        strip_price_list = request.POST.getlist("strip_price[]")
        tax_list = request.POST.getlist("tax_percent[]")
        discount_list = request.POST.getlist("discount_amount[]")

        # Validation
        if not any(variant_ids):
            messages.error(request, "Please add at least one medicine!")
            return redirect("medicine:add_purchase")

        row_count = max(len(variant_ids), len(qty_strips_list))
        for index in range(row_count):
            variant_id = variant_ids[index].strip() if index < len(variant_ids) else ""
            quantity = qty_strips_list[index].strip() if index < len(qty_strips_list) else ""

            if not variant_id:
                messages.error(request, "Please select a medicine for every item.")
                return redirect("medicine:add_purchase")
            try:
                pack_count = int(quantity)
            except (TypeError, ValueError):
                pack_count = 0
            if pack_count < 1:
                messages.error(request, "Enter at least 1 pack for every selected medicine.")
                return redirect("medicine:add_purchase")

        selected_variant_ids = [v_id for v_id in variant_ids if v_id]

        if len(selected_variant_ids) != len(set(selected_variant_ids)):
            messages.error(
                request,
                "Please add each medicine only once in a purchase.",
            )
            return redirect("medicine:add_purchase")

        # Pending validation
        pending_item = (
            PurchaseItem.objects.select_related("purchase","medicine_variant__medicine",)
            .filter(medicine_variant_id__in=selected_variant_ids,purchase__status="ordered",)
            .first()
        )

        if pending_item:

            medicine_name = pending_item.medicine_variant.medicine.name

            messages.error(request,f"{medicine_name} already has a pending purchase order.",)

            return redirect("medicine:purchase_detail",hid=_hashid.encode_id(pending_item.purchase_id),)

        # Purchase Create
        purchase = Purchase.objects.create(
            vendor=vendor,
            total_amount=0,
            status="ordered",
        )

        grand_total = Decimal("0.00")

        for (
            v_id,
            qty_str,
            ups_str,
            strip_price_str,
            tax_str,
            discount_str,
        ) in zip(
            variant_ids,
            qty_strips_list,
            ups_list,
            strip_price_list,
            tax_list,
            discount_list,
        ):

            if not v_id:
                continue

            variant = get_object_or_404(MedicineVariant,pk=v_id,)

            # Convert values
            qty_strips = int(qty_str or 0)
            unit_per_strip = int(ups_str or 1)

            strip_price = Decimal(strip_price_str or "0")
            tax_percent = Decimal(tax_str or "0")
            discount_amount = Decimal(discount_str or "0")

            # Total units
            total_units = qty_strips * unit_per_strip

            # Price calculations
            subtotal = Decimal(qty_strips) * strip_price

            tax_amount = (
                subtotal * tax_percent
            ) / Decimal("100")

            final_amount = (subtotal + tax_amount - discount_amount)

            effective_unit_cost = (final_amount / total_units if total_units > 0 else Decimal("0"))

            # Save Purchase Item
            PurchaseItem.objects.create(
                purchase=purchase,
                medicine_variant=variant,

                quantity_strips=qty_strips,
                unit_per_strip=unit_per_strip,

                strip_price=strip_price,
                tax_percent=tax_percent,
                discount_amount=discount_amount,

                total_units=total_units,
                final_amount=final_amount,
                effective_unit_cost=effective_unit_cost,
            )

            grand_total += final_amount

        purchase.total_amount = grand_total
        purchase.save()

        messages.success(request,f"Purchase order created successfully. Total ₹{grand_total}",)
        return redirect("medicine:purchase_list")

class ReceivePurchaseView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request, hid):
        try:
            pk = _hashid.decode_hash(hid)
        except Exception:
            return get_object_or_404(Purchase, id=0)

        purchase = get_object_or_404(
            Purchase.objects.select_related("vendor").prefetch_related("items__medicine_variant__medicine")
            ,pk=pk,)

        # Already received validation
        if purchase.status == "received":
            messages.warning(request, "Purchase already received.")
            return redirect("medicine:purchase_detail", hid=_hashid.encode_id(pk))

        context = {"purchase": purchase,}

        return render(request,"medicine/receive_purchase.html",context,)

    def post(self, request, hid):
        try:
            pk = _hashid.decode_hash(hid)
        except Exception:
            return get_object_or_404(Purchase, id=0)

        purchase = get_object_or_404(Purchase.objects.prefetch_related("items__medicine_variant"),pk=pk,)

        # Prevent duplicate receive
        if purchase.status == "received":
            messages.warning(request, "Purchase already received.")
            return redirect("medicine:purchase_detail", hid=_hashid.encode_id(pk))

        item_ids = request.POST.getlist("item_id[]")
        received_qty_list = request.POST.getlist("received_quantity_strips[]")
        strip_price_list = request.POST.getlist("strip_price[]")
        tax_list = request.POST.getlist("tax_percent[]")
        discount_list = request.POST.getlist("discount_amount[]")
        mfg_date_list = request.POST.getlist("mfg_date[]")
        exp_date_list = request.POST.getlist("exp_date[]")

        from django.db import transaction
        grand_total = Decimal("0.00")

        with transaction.atomic():
            for (
                item_id,
                received_qty_str,
                strip_price_str,
                tax_str,
                discount_str,
                mfg_date_str,
                exp_date_str,
            ) in zip(item_ids,received_qty_list,strip_price_list,tax_list,discount_list,
            mfg_date_list,exp_date_list,):

                purchase_item = get_object_or_404(PurchaseItem,pk=item_id,purchase=purchase,)
    
                # Lock the variant to prevent race conditions when updating stock
                variant = MedicineVariant.objects.select_for_update().get(pk=purchase_item.medicine_variant_id)
    
                # Convert values
                received_qty = int(received_qty_str or 0)
                strip_price = Decimal(strip_price_str or "0")
                tax_percent = Decimal(tax_str or "0")
                discount_amount = Decimal(discount_str or "0")
    
                # Total units
                total_units = (
                    received_qty *
                    purchase_item.unit_per_strip
                )
    
                # Price calculations
                subtotal = (
                    Decimal(received_qty) *
                    strip_price
                )
    
                tax_amount = (
                    subtotal * tax_percent
                ) / Decimal("100")
    
                final_amount = (
                    subtotal +
                    tax_amount -
                    discount_amount
                )
    
                effective_unit_cost = (
                    final_amount / total_units
                    if total_units > 0
                    else Decimal("0")
                )
    
                # Save receive details
                purchase_item.received_quantity_strips = received_qty
                purchase_item.strip_price = strip_price
                purchase_item.tax_percent = tax_percent
                purchase_item.discount_amount = discount_amount
                purchase_item.total_units = total_units
                purchase_item.final_amount = final_amount
                purchase_item.effective_unit_cost = (
                    effective_unit_cost
                )
                purchase_item.is_received = True
                purchase_item.save()
    
                # Stock update
                variant.stock += total_units
    
                # Initial costing
                variant.cost_price = effective_unit_cost
                variant.unit_per_strip = (
                    purchase_item.unit_per_strip
                )
                
                if mfg_date_str:
                    variant.mfg_date = mfg_date_str
                if exp_date_str:
                    variant.exp_date = exp_date_str
    
                variant.save()
    
                grand_total += final_amount
    
            # Purchase update
            purchase.total_amount = grand_total
            purchase.status = "received"
            purchase.save()

        messages.success(request,"Purchase received successfully.")

        return redirect("medicine:purchase_detail", hid=_hashid.encode_id(purchase.pk))

class PurchaseDetailView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"
    def get(self, request, hid):
        try:
            pk = _hashid.decode_hash(hid)
        except Exception:
            return get_object_or_404(Purchase, id=0)

        purchase = get_object_or_404(
            Purchase.objects.select_related("vendor").prefetch_related("items__medicine_variant__medicine"),
            pk=pk,
        )
        return render(request, "medicine/purchase_detail.html", {"purchase": purchase})

# Medicine Import 
class ImportMedicineView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"
    MAX_UPLOAD_SIZE = 5 * 1024 * 1024
    STOCK_OPTIONS = {'add', 'replace', 'keep'}
    IMPORT_TYPES = {'full', 'names_only'}

    def _summary(self, rows):
        return {
            'total': len(rows),
            'new_medicine': sum(row.get('status') == 'New medicine' for row in rows),
            'new_variant': sum(row.get('status') == 'New variant' for row in rows),
            'update': sum(row.get('status') == 'Update existing' for row in rows),
            'error': sum(row.get('status') == 'Error' for row in rows),
            'importable': sum(row.get('status') != 'Error' for row in rows),
        }

    def _render_preview(self, request, rows=None, error=None):
        preview = request.session.get('medicine_import_preview', {})
        rows = rows if rows is not None else preview.get('rows', [])
        last_import = request.session.get('medicine_last_import', {})
        import_type = preview.get('import_type', 'full')
        show_duplicate_warning = (
            import_type == 'full'
            and
            preview.get('stock_option') == 'add'
            and bool(preview.get('file_hash'))
            and preview.get('file_hash') == last_import.get('file_hash')
        )
        if error:
            messages.error(request, error)
        summary = self._summary(rows)
        sheet_counts = []
        if import_type == 'names_only':
            summary.update({
                'new': sum(row.get('status') == 'New' for row in rows),
                'already_exists': sum(row.get('status') == 'Already exists' for row in rows),
                'error': sum(row.get('status') == 'Error' for row in rows),
                'importable': sum(row.get('status') == 'New' for row in rows),
            })
            by_sheet = {}
            for row in rows:
                sheet_name = row.get('sheet_name', '')
                counts = by_sheet.setdefault(sheet_name, {'sheet_name': sheet_name, 'total': 0, 'new': 0, 'already_exists': 0, 'error': 0})
                counts['total'] += 1
                if row.get('status') == 'New':
                    counts['new'] += 1
                elif row.get('status') == 'Already exists':
                    counts['already_exists'] += 1
                elif row.get('status') == 'Error':
                    counts['error'] += 1
            sheet_counts = list(by_sheet.values())

        return render(request, 'medicine/import_medicine.html', {
            'step': 'preview',
            'preview_rows': rows,
            'summary': summary,
            'import_type': import_type,
            'sheet_counts': sheet_counts,
            'stock_option': preview.get('stock_option', 'add'),
            'stock_option_label': {
                'add': 'Add to existing stock',
                'replace': 'Replace existing stock',
                'keep': "Don't change stock of existing variants",
            }.get(preview.get('stock_option'), 'Add to existing stock'),
            'duplicate_import_warning': show_duplicate_warning,
            'last_import_date': last_import.get('date', ''),
        })

    def get(self, request):
        if request.GET.get('download_sample') == '1':
            response = HttpResponse(
                generate_sample_excel(),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            )
            response['Content-Disposition'] = 'attachment; filename="medicine_import_sample.xlsx"'
            return response
        if request.GET.get('download_errors') == '1':
            error_rows = request.session.get('medicine_import_errors', [])
            response = HttpResponse(
                generate_error_excel(error_rows),
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            )
            response['Content-Disposition'] = 'attachment; filename="medicine_import_errors.xlsx"'
            return response
        request.session.pop('medicine_import_preview', None)
        return render(request, 'medicine/import_medicine.html', {'step': 'upload'})

    def post(self, request):
        action = request.POST.get('action', 'upload')
        if action == 'cancel':
            request.session.pop('medicine_import_preview', None)
            return render(request, 'medicine/import_medicine.html', {'step': 'upload'})

        if action == 'upload':
            request.session.pop('medicine_import_preview', None)
            import_type = request.POST.get('import_type', 'full')
            stock_option = request.POST.get('stock_option', '')
            excel_file = request.FILES.get('excel_file')
            if import_type not in self.IMPORT_TYPES:
                messages.error(request, 'Select a valid import type.')
                return render(request, 'medicine/import_medicine.html', {'step': 'upload'})
            if import_type == 'full' and stock_option not in self.STOCK_OPTIONS:
                messages.error(request, 'Select a stock option before uploading.')
                return render(request, 'medicine/import_medicine.html', {'step': 'upload'})
            if not excel_file:
                messages.error(request, 'Please upload an Excel file.')
                return render(request, 'medicine/import_medicine.html', {'step': 'upload'})
            if not excel_file.name.lower().endswith('.xlsx'):
                messages.error(request, 'Only .xlsx files are supported.')
                return render(request, 'medicine/import_medicine.html', {'step': 'upload'})
            if excel_file.size > self.MAX_UPLOAD_SIZE:
                messages.error(request, 'The Excel file must be 5 MB or smaller.')
                return render(request, 'medicine/import_medicine.html', {'step': 'upload'})

            content = excel_file.read()
            file_hash = hashlib.sha256(content).hexdigest()
            try:
                rows = (
                    parse_names_only_excel(BytesIO(content))
                    if import_type == 'names_only'
                    else parse_medicine_excel(BytesIO(content))
                )
            except MissingRequiredHeaders as exc:
                messages.error(request, str(exc))
                return render(request, 'medicine/import_medicine.html', {'step': 'upload'})
            except Exception as exc:
                messages.error(request, f'Could not read the Excel file: {exc}')
                return render(request, 'medicine/import_medicine.html', {'step': 'upload'})

            if not rows:
                messages.error(request, 'The uploaded workbook contains no data rows.')
                return render(request, 'medicine/import_medicine.html', {'step': 'upload'})
            request.session['medicine_import_preview'] = {
                'rows': rows,
                'file_hash': file_hash,
                'stock_option': stock_option,
                'import_type': import_type,
            }
            return self._render_preview(request, rows)

        if action == 'import':
            preview = request.session.get('medicine_import_preview')
            if not preview or not preview.get('rows'):
                messages.error(request, 'No preview is available. Upload the file again.')
                return render(request, 'medicine/import_medicine.html', {'step': 'upload'})

            last_import = request.session.get('medicine_last_import', {})
            is_duplicate_add = (
                preview.get('import_type', 'full') == 'full'
                and
                preview.get('stock_option') == 'add'
                and preview.get('file_hash') == last_import.get('file_hash')
            )
            if is_duplicate_add and request.POST.get('confirm_duplicate') != 'on':
                return self._render_preview(
                    request,
                    error='Confirm that you want to add this file to existing stock again.',
                )

            if preview.get('import_type') == 'names_only':
                result = import_names_only_rows(preview['rows'])
            else:
                result = import_medicine_rows(preview['rows'], preview.get('stock_option', 'add'))
            request.session['medicine_import_errors'] = result['error_rows']
            imported_at = timezone.localtime()
            request.session['medicine_last_import'] = {
                'file_hash': preview.get('file_hash'),
                'date': imported_at.strftime('%d %b %Y %H:%M'),
            }
            summary = {
                'total': result['total'],
                'imported': result['success_count'],
                'error': len(result['error_rows']),
                'already_exists': sum(row.get('status') == 'Already exists' for row in preview['rows']),
            }
            request.session.pop('medicine_import_preview', None)
            return render(request, 'medicine/import_medicine.html', {
                'step': 'done',
                'summary': summary,
            })

        messages.error(request, 'Invalid import action. Start again by uploading the workbook.')
        return render(request, 'medicine/import_medicine.html', {'step': 'upload'})


class MedicineTypeListView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request):
        types = (
            MedicineType.objects.annotate(medicine_count=Count("medicines"))
            .order_by("sort_order", "name")
        )
        next_sort_order = (MedicineType.objects.order_by("-sort_order").values_list("sort_order", flat=True).first() or 0) + 1
        return render(request, "medicine/medicine_types.html", {"dose_units": doses.UNITS, "types": types, "next_sort_order": next_sort_order})

    def post(self, request):
        name = request.POST.get("name", "").strip()
        sort_order_raw = request.POST.get("sort_order", "0").strip()
        is_active = (
            request.POST.get("is_active") == "on"
            or request.POST.get("is_active") == "true"
            or request.POST.get("is_active") == "1"
        )

        if not name:
            messages.error(request, "Medicine type name is required.")
            return redirect("medicine:medicine_types")

        if MedicineType.objects.filter(name__iexact=name).exists():
            messages.error(request, f"Medicine type '{name}' already exists.")
            return redirect("medicine:medicine_types")

        try:
            sort_order = int(sort_order_raw)
        except (ValueError, TypeError):
            sort_order = 0

        form = DoseSettingsForm(request.POST)
        if not form.is_valid():
            messages.error(request, form.errors.as_text())
            return redirect("medicine:medicine_types")
        MedicineType.objects.create(
            **form.cleaned_data,
            name=name,
            sort_order=sort_order,
            is_active=is_active,
        )
        messages.success(request, f'Medicine type "{name}" added successfully.')
        return redirect("medicine:medicine_types")


class EditMedicineTypeView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request, pk):
        med_type = get_object_or_404(MedicineType, pk=pk)
        return render(request, "medicine/edit_medicine_type.html", {"med_type": med_type, "dose_units": doses.UNITS})

    def post(self, request, pk):
        med_type = get_object_or_404(MedicineType, pk=pk)
        name = request.POST.get("name", "").strip()
        sort_order_raw = request.POST.get("sort_order", "0").strip()
        is_active = (
            request.POST.get("is_active") == "on"
            or request.POST.get("is_active") == "true"
            or request.POST.get("is_active") == "1"
        )

        if not name:
            messages.error(request, "Medicine type name is required.")
            return redirect("medicine:edit_medicine_type", pk=pk)

        if MedicineType.objects.filter(name__iexact=name).exclude(pk=pk).exists():
            messages.error(request, f"Medicine type '{name}' already exists.")
            return redirect("medicine:edit_medicine_type", pk=pk)

        try:
            sort_order = int(sort_order_raw)
        except (ValueError, TypeError):
            sort_order = 0

        form = DoseSettingsForm(request.POST)
        if not form.is_valid():
            messages.error(request, form.errors.as_text())
            return redirect("medicine:edit_medicine_type", pk=pk)
        for field, value in form.cleaned_data.items():
            setattr(med_type, field, value)
        med_type.name = name
        med_type.sort_order = sort_order
        med_type.is_active = is_active
        med_type.save()

        messages.success(request, f'Medicine type "{name}" updated successfully.')
        return redirect("medicine:medicine_types")


class DeleteMedicineTypeView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request, pk):
        return HttpResponseNotAllowed(["POST"])

    def post(self, request, pk):
        med_type = get_object_or_404(MedicineType, pk=pk)
        med_count = med_type.medicines.count()

        if med_count > 0:
            messages.error(
                request,
                f"This type is used by {med_count} medicines. Deactivate it instead.",
            )
            return redirect("medicine:medicine_types")

        name = med_type.name
        med_type.delete()
        messages.success(request, f'Medicine type "{name}" deleted successfully.')
        return redirect("medicine:medicine_types")
