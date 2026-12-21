from django.contrib import admin
from django.db.models import F
from unfold.admin import ModelAdmin

from .models import Medicine, MedicineType, MedicineVariant, Purchase, PurchaseItem, Vendor


class MedicineVariantInline(admin.TabularInline):
    model = MedicineVariant
    extra = 0


class PurchaseItemInline(admin.TabularInline):
    model = PurchaseItem
    extra = 0
    autocomplete_fields = ('medicine_variant',)


class LowStockFilter(admin.SimpleListFilter):
    title = 'Low stock'
    parameter_name = 'low_stock'

    def lookups(self, request, model_admin):
        return (('1', 'At or below alert level'),)

    def queryset(self, request, queryset):
        if self.value() == '1':
            return queryset.filter(stock__lte=F('low_stock_alert'))
        return queryset


@admin.register(MedicineType)
class MedicineTypeAdmin(ModelAdmin):
    list_display = ('name', 'is_active', 'sort_order', 'created_at')
    list_filter = ('is_active', 'created_at')
    search_fields = ('name',)
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_per_page = 50
    readonly_fields = ('created_at',)


@admin.register(Medicine)
class MedicineAdmin(ModelAdmin):
    list_display = ('name', 'medicine_type', 'variant_summary', 'total_stock', 'lowest_price', 'is_active')
    search_fields = ('name', 'short_name', 'company', 'medicine_type__name')
    list_filter = ('medicine_type', 'is_active', 'created_at')
    date_hierarchy = 'created_at'
    ordering = ('-created_at',)
    list_per_page = 50
    list_select_related = ('medicine_type',)
    autocomplete_fields = ('medicine_type',)
    readonly_fields = ('created_at',)
    inlines = (MedicineVariantInline,)

    @admin.display(description='Variant')
    def variant_summary(self, obj):
        return ', '.join(v.power for v in obj.variants.all()) or '—'

    @admin.display(description='Stock')
    def total_stock(self, obj):
        return sum(v.stock for v in obj.variants.all())

    @admin.display(description='Price')
    def lowest_price(self, obj):
        prices = [v.selling_price for v in obj.variants.all()]
        return min(prices) if prices else None


@admin.register(MedicineVariant)
class MedicineVariantAdmin(ModelAdmin):
    list_display = ('medicine', 'power', 'stock', 'selling_price', 'cost_price', 'exp_date', 'is_low_stock')
    search_fields = ('medicine__name', 'medicine__short_name', 'power')
    list_filter = ('medicine__medicine_type', 'mfg_date', 'exp_date', LowStockFilter)
    date_hierarchy = 'exp_date'
    ordering = ('-exp_date', '-pk')
    list_per_page = 50
    list_select_related = ('medicine', 'medicine__medicine_type')
    autocomplete_fields = ('medicine',)


@admin.register(Vendor)
class VendorAdmin(ModelAdmin):
    list_display = ('name', 'phone', 'email')
    search_fields = ('name', 'phone', 'email')
    ordering = ('name',)
    list_per_page = 50


@admin.register(Purchase)
class PurchaseAdmin(ModelAdmin):
    list_display = ('vendor', 'date', 'status', 'total_amount', 'created_at')
    list_filter = ('status', 'date')
    search_fields = ('vendor__name', 'vendor__phone', 'vendor__email')
    date_hierarchy = 'date'
    ordering = ('-date', '-pk')
    list_per_page = 50
    list_select_related = ('vendor',)
    autocomplete_fields = ('vendor',)
    readonly_fields = ('date', 'created_at')
    inlines = (PurchaseItemInline,)


@admin.register(PurchaseItem)
class PurchaseItemAdmin(ModelAdmin):
    list_display = ('purchase', 'medicine_variant', 'quantity_strips', 'total_units', 'final_amount')
    list_filter = ('purchase__date',)
    search_fields = ('purchase__vendor__name', 'medicine_variant__medicine__name', 'medicine_variant__power')
    date_hierarchy = 'purchase__date'
    ordering = ('-purchase__date', '-pk')
    list_per_page = 50
    list_select_related = ('purchase__vendor', 'medicine_variant__medicine')
    autocomplete_fields = ('purchase', 'medicine_variant')
