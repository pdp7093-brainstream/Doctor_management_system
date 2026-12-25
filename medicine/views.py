from collections import Counter
from django.shortcuts import render, redirect, get_object_or_404
from doctor import hashid as _hashid
from django.views import View
from django.contrib.auth.mixins import LoginRequiredMixin
from django.http import HttpResponse, HttpResponseForbidden, JsonResponse, HttpResponseNotAllowed
from django.db.models import Q, Exists, OuterRef, Subquery, Count, F, Max
from .models import *
from . import doses
from .forms import DoseSettingsForm, InventoryForm, MedicineForm, RestockForm, VendorForm
from .services.purchases import (finish_receipt, receive_item, save_bill, money, LineForm,
                                 lock_inventory, apply_inventory)
from clinic.models import ClinicSettings
from django.core.exceptions import ValidationError
from django.http import Http404
from django.db import transaction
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
    _generate_short_name,
    generate_error_excel,
    generate_sample_excel,
    import_medicine_rows,
    import_names_only_rows,
    parse_medicine_excel,
    parse_names_only_excel,
)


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
            .annotate(unpriced=Exists(MedicineVariant.objects.filter(medicine_id=OuterRef("pk"), selling_price=0)))
            .all()
            .order_by("-created_at")
        )
        if search:
            medicines_list = medicines_list.filter(
                Q(variants__power__icontains=search)
                | Q(name__icontains=search)
                | Q(short_name__icontains=search)
                | Q(company__icontains=search)
                | Q(medicine_type__name__icontains=search)
            ).distinct()
        low_stock_medicines = MedicineVariant.objects.filter(
            medicine_id=OuterRef("pk"),
            medicine__is_active=True,
            stock__gt=0,
            stock__lte=F("low_stock_alert"),
        )
        out_of_stock_medicines = MedicineVariant.objects.filter(
            medicine_id=OuterRef("pk"), medicine__is_active=True, stock=0
        )
        if selected_type:
            medicines_list = medicines_list.filter(medicine_type_id=selected_type)
        if selected_company:
            medicines_list = medicines_list.filter(company=selected_company)
        if selected_pack == "complete":
            medicines_list = medicines_list.filter(unpriced=False)
        elif selected_pack == "incomplete":
            medicines_list = medicines_list.filter(unpriced=True)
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

        all_rows = MedicineVariant.objects.filter(medicine__in=medicines_list).count()
        if selected_stock_tab == "low":
            medicines_list = medicines_list.filter(is_active=True).filter(Exists(low_stock_medicines))
        elif selected_stock_tab == "out":
            medicines_list = medicines_list.filter(is_active=True).filter(Exists(out_of_stock_medicines))
        elif selected_stock_tab == "noprice":
            medicines_list = medicines_list.filter(unpriced=True)
        medicine_rows = []
        for medicine in medicines_list:
            entries = list(medicine.variants.all())
            counts = Counter(entry.power for entry in entries)
            for entry in entries:
                entry.duplicate_strength = counts[entry.power] > 1
                entry.medicine = medicine
                medicine_rows.append(entry)

        paginator = Paginator(medicine_rows, 20)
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
                params.pop("restock", None)
                params.pop(key, None)
                params.pop("page", None)
                query = params.urlencode()
                filter_chips.append({
                    "label": label,
                    "url": "?" + query if query else request.path,
                })
        pagination_params = request.GET.copy()
        pagination_params.pop("restock", None)
        pagination_params.pop("page", None)
        pagination_params.pop("stock_tab", None)
        stock_tab_urls = {}
        for tab_value in ("", "low", "out", "noprice"):
            tab_params = request.GET.copy()
            tab_params.pop("restock", None)
            tab_params.pop("page", None)
            tab_params.pop("stock_tab", None)
            if tab_value:
                tab_params["stock_tab"] = tab_value
            query = tab_params.urlencode()
            stock_tab_urls[tab_value or "all"] = "?" + query if query else request.path
        medicine_counts = Medicine.objects.annotate(unpriced=Exists(MedicineVariant.objects.filter(medicine_id=OuterRef("pk"), selling_price=0)))
        active_medicine_counts = medicine_counts.filter(is_active=True)
        tab_counts = {
            "all": all_rows,
            "low": active_medicine_counts.filter(Exists(low_stock_medicines)).count(),
            "out": active_medicine_counts.filter(Exists(out_of_stock_medicines)).count(),
            "noprice": medicine_counts.filter(unpriced=True).count(),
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


class RestockView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = 'doctor:login'

    def get(self, request, pk):
        variant = get_object_or_404(MedicineVariant.objects.select_related('medicine'), pk=pk, medicine__is_active=True)
        return render(request, 'medicine/_restock.html', {'variant': variant, 'form': RestockForm(variant)})

    @transaction.atomic
    def post(self, request, pk):
        variant = get_object_or_404(MedicineVariant.objects.select_for_update(), pk=pk, medicine__is_active=True)
        form = RestockForm(variant, request.POST)
        if not form.is_valid():
            return render(request, 'medicine/_restock.html', {'variant': variant, 'form': form}, status=400)
        data = form.cleaned_data
        purchase = Purchase.objects.create(vendor=data['vendor'])
        # A quick receipt is counted in stock units, even for a partly opened strip.
        item = PurchaseItem(
            purchase=purchase, medicine_variant=variant, quantity_strips=data['quantity'],
            unit_per_strip=1, batch_no=data['batch_no'],
        )
        amount = receive_item(item, data['quantity'], data['cost_price'],
                              expiry_date=data['expiry_date'], loose_units=True)
        finish_receipt(purchase, amount)
        message = f'{variant.medicine.name} {variant.power} restocked: {doses.number(variant.stock)} → {doses.number(variant.stock + item.total_units)}'
        messages.success(request, message)
        return JsonResponse({'success': True, 'message': message})


class AddMedicineView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"
    template_name = "medicine/add_medicine1.html"

    def get(self, request, hid=None):
        return self.form_page(request, hid)

    @transaction.atomic
    def post(self, request, hid=None):
        return self.form_page(request, hid)

    def form_page(self, request, hid):
        medicine = Medicine()
        record = MedicineVariant()
        if hid:
            medicines = Medicine.objects.all()
            if request.method == "POST":
                medicines = medicines.select_for_update()
            try:
                pk = _hashid.decode_hash(hid)
            except ValueError:
                return HttpResponse(status=404)
            medicine = get_object_or_404(medicines, pk=pk)
            records = medicine.variants.order_by("pk")
            if request.method == "POST":
                records = records.select_for_update()
            key = request.GET.get("entry")
            if key and not key.isdecimal():
                return HttpResponse(status=404)
            if key:
                record = get_object_or_404(records, pk=int(key))
            else:
                record = records.first() or MedicineVariant()

        data = request.POST if request.method == "POST" else None
        form = MedicineForm(data, instance=medicine)
        inventory = InventoryForm(data, instance=record)
        if data is not None and all([form.is_valid(), inventory.is_valid()]):
            if not medicine.pk:
                codes = {code.casefold() for code in Medicine.objects.values_list("short_name", flat=True)}
                medicine.short_name = _generate_short_name(medicine.name[:50], codes)
            form.save()
            if record.pk:
                inventory.save()
            else:
                # Medicine.save created the only row. Keep its primary key.
                default = medicine.variants.get()
                for field, value in inventory.cleaned_data.items():
                    setattr(default, field, value)
                default.save()
            return redirect("medicine:manage_medicine")
        return render(request, self.template_name, {
            "form": form, "inventory": inventory, "medicine": medicine,
        })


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


class EditMedicineView(AddMedicineView):
    template_name = "medicine/edit_medicine.html"


class MedicineSearchView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = "doctor:login"

    def get(self, request):
        query = request.GET.get("q", "").strip()

        if len(query) < 2:
            return JsonResponse({"medicines": []})

        medicines = (
            Medicine.objects.select_related("medicine_type")
            .filter(
                Q(variants__power__icontains=query)
                | Q(name__icontains=query)
                | Q(short_name__icontains=query)
                | Q(company__icontains=query)
                | Q(medicine_type__name__icontains=query)
            )
            .prefetch_related("variants")
            .filter(is_active=True).distinct()[:10]
        )

        data = []
        for med in medicines:
            variants = [
                {
                    "id": v.id,
                    "power": v.power,
                    "price": str(v.selling_price),  # ← use selling_price
                    "stock": float(v.stock),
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
                Q(variants__power__icontains=query)
                | Q(name__icontains=query)
                | Q(short_name__icontains=query)
                | Q(company__icontains=query)
                | Q(medicine_type__name__icontains=query)
            )
        medicines = (
            Medicine.objects.select_related('medicine_type')
            .prefetch_related('variants')
            .filter(medicine_filter).distinct()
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
                    'stock': float(variant.stock),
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
                'price_not_set': not any(Decimal(v['price']) for v in variants),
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
                Q(power__icontains=query)
                | Q(medicine__name__icontains=query)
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
            "stock": float(v.stock),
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
        form = VendorForm(request.POST)
        if not form.is_valid():
            return render(request, "medicine/add_vendor.html", {"vendor": form.instance, "form": form})
        vendor = form.save()
        messages.success(request, f'Vendor "{vendor.name}" added successfully!')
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
        form = VendorForm(request.POST, instance=vendor)
        if not form.is_valid():
            return render(request, "medicine/edit_vendor.html", {"vendor": form.instance, "form": form})
        vendor = form.save()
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
                Q(vendor__name__icontains=search) | Q(invoice_no__icontains=search)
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


def purchase_record(hid, *, lock=False):
    try:
        pk = _hashid.decode_hash(hid)
    except ValueError:
        raise Http404
    records = Purchase.objects.select_for_update() if lock else Purchase.objects
    return get_object_or_404(records, pk=pk)


class DeletePurchaseView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = 'doctor:login'

    @transaction.atomic
    def post(self, request, hid):
        purchase = purchase_record(hid, lock=True)
        try:
            with transaction.atomic():
                variants, changes = lock_inventory(purchase, [])
                apply_inventory(variants, changes, {})
                purchase.delete()
        except ValidationError as error:
            messages.error(request, error.messages[0])
        else:
            messages.success(request, 'Purchase deleted successfully.')
        return redirect('medicine:purchase_list')


def purchase_option(variant, last=None):
    size = variant.pack_size
    price = variant.cost_price
    bulk = price * 1000 / size if size else 0
    if last:
        if last.price_unit == 'pack':
            price = last.strip_price
            bulk = price * 1000 / size if size else 0
        else:
            bulk = last.strip_price
            price = bulk * (size or 1) / 1000
    return {
        'id': variant.pk, 'name': f'{variant.medicine.name} {variant.power}'.strip(),
        'pack': variant.pack_name, 'plural': variant.pack_plural, 'size': size,
        'unit': variant.pack_unit, 'price': money(price), 'bulk': money(bulk) if size else 0,
        'selling': variant.selling_price,
    }


class PurchaseMedicinesView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = 'doctor:login'

    def get(self, request):
        term = request.GET.get('q', '').strip()
        variants = list(MedicineVariant.objects.select_related('medicine').filter(
            Q(medicine__name__icontains=term) | Q(medicine__short_name__icontains=term)
            | Q(power__icontains=term), medicine__is_active=True).order_by('medicine__name', 'pk')[:20])
        last = PurchaseItem.objects.filter(medicine_variant=OuterRef('pk'), purchase__status='received').order_by('-purchase_id')
        ids = MedicineVariant.objects.filter(pk__in=[v.pk for v in variants]).annotate(
            last_id=Subquery(last.values('pk')[:1])).values_list('last_id', flat=True)
        prices = {item.medicine_variant_id: item for item in PurchaseItem.objects.filter(pk__in=ids)}
        return JsonResponse({'options': [purchase_option(v, prices.get(v.pk)) for v in variants]})

    @transaction.atomic
    def post(self, request):
        name = request.POST.get('name', '').strip()
        kind = request.POST.get('medicine_type', '')
        pack = request.POST.get('pack', '')
        unit = request.POST.get('pack_unit', '')
        if (not name or len(name) > 200 or not kind.isdecimal() or len(kind) > 18
                or not MedicineType.objects.filter(pk=kind, is_active=True).exists()
                or pack not in MedicineVariant.PACK_NAMES or unit not in doses.PACK_UNITS):
            return JsonResponse({'error': 'Check the medicine name, type and pack.'}, status=400)
        try:
            size = MedicineVariant._meta.get_field('pack_size').clean(request.POST.get('pack_size'), None)
            if not size:
                raise ValidationError('Enter the pack size.')
        except ValidationError as error:
            return JsonResponse({'error': error.messages[0]}, status=400)
        codes = {code.casefold() for code in Medicine.objects.values_list('short_name', flat=True)}
        medicine = Medicine.objects.create(name=name, medicine_type_id=kind,
                                           short_name=_generate_short_name(name[:50], codes))
        variant = medicine.variants.get()
        variant.unit, variant.pack_size, variant.pack_unit = pack, size, unit
        variant.save()
        return JsonResponse(purchase_option(variant))


class AddPurchaseView(LoginRequiredMixin, StaffRequiredMixin, View):
    login_url = 'doctor:login'

    def get(self, request, hid=None):
        purchase = purchase_record(hid) if hid else None
        rows = []
        gst = ClinicSettings.get().default_gst
        rates = {0, 5, 12, 18, gst}
        if purchase:
            if not purchase.items.filter(bought_unit__gt='').exists():
                return redirect('medicine:purchase_detail', hid=hid)
            for item in purchase.items.select_related('medicine_variant__medicine').order_by('pk'):
                rates.add(item.tax_percent)
                rows.append({'medicine': purchase_option(item.medicine_variant, item),
                             **{key: getattr(item, key) for key in LineForm.base_fields}})
        elif request.GET.get('variant', '').isdecimal():
            variant = get_object_or_404(MedicineVariant, pk=request.GET['variant'])
            pending = Purchase.objects.filter(items__medicine_variant=variant, status='ordered').first()
            if pending:
                messages.warning(request, f'{variant.medicine.name} already has a pending order.')
                return redirect('medicine:purchase_detail', hid=_hashid.encode_id(pending.pk))
            last = variant.purchaseitem_set.filter(purchase__status='received').order_by('-purchase_id').first()
            rows.append({'medicine': purchase_option(variant, last)})
        return render(request, 'medicine/add_purchase.html', {
            'vendors': Vendor.objects.order_by('name'), 'purchase': purchase, 'rows': rows,
            'invoice_date': purchase.date if purchase else timezone.localdate(),
            'types': MedicineType.objects.filter(is_active=True), 'packs': MedicineVariant.PACK_NAMES,
            'units': doses.PACK_UNITS, 'rates': sorted(rates), 'gst': gst,
        })

    @transaction.atomic
    def post(self, request, hid=None):
        purchase = purchase_record(hid, lock=True) if hid else Purchase()
        if hid and not purchase.items.filter(bought_unit__gt='').exists():
            return redirect('medicine:purchase_detail', hid=hid)
        try:
            save_bill(purchase, request.POST, request.FILES, ClinicSettings.get().default_gst)
        except ValidationError as error:
            if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
                return JsonResponse({'error': error.messages[0]}, status=400)
            messages.error(request, error.messages[0])
            return redirect(request.path)
        messages.success(request, 'Purchase saved and stock updated.')
        if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
            from django.urls import reverse
            return JsonResponse({'url': reverse('medicine:purchase_detail', args=[_hashid.encode_id(purchase.pk)])})
        return redirect('medicine:purchase_detail', hid=_hashid.encode_id(purchase.pk))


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

    @transaction.atomic
    def post(self, request, hid):
        try:
            pk = _hashid.decode_hash(hid)
        except Exception:
            return get_object_or_404(Purchase, id=0)

        purchase = get_object_or_404(Purchase.objects.select_for_update(), pk=pk)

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

        grand_total = Decimal("0.00")
        for item_id, qty, price, tax, discount, mfg, expiry in zip(
            item_ids, received_qty_list, strip_price_list, tax_list, discount_list,
            mfg_date_list, exp_date_list,
        ):
            item = get_object_or_404(PurchaseItem, pk=item_id, purchase=purchase)
            grand_total += receive_item(
                item, int(qty or 0), Decimal(price or '0'), Decimal(tax or '0'),
                Decimal(discount or '0'), mfg, expiry,
            )
        finish_receipt(purchase, grand_total)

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
            'new_variant': sum(row.get('status') == 'New strength' for row in rows),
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
                'keep': "Don't change stock of existing medicines",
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
