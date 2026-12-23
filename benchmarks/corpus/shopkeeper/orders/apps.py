from django.apps import AppConfig


class OrdersConfig(AppConfig):
    name = "shopkeeper.orders"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        # Implicitly connect signal handlers decorated with @receiver.
        from . import signals
