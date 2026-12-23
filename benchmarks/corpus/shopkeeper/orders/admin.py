from django.contrib import admin

from .models import Customer, Order


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("id", "customer", "status", "created")
    list_filter = ("status",)
    actions = ["mark_paid"]

    @admin.action(description="Mark selected orders as paid")
    def mark_paid(self, request, queryset):
        for order in queryset:
            order.mark_paid()


admin.site.register(Customer)
