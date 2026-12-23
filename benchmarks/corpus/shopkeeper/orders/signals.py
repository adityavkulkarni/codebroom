"""Signal receivers. OrdersConfig.ready() imports this module; @receiver connects them."""
import logging

from django.db.models.signals import post_save
from django.dispatch import receiver

from .models import Order

log = logging.getLogger(__name__)


@receiver(post_save, sender=Order)
def order_saved(sender, instance, created, **kwargs):
    if created:
        log.info("new order %s for %s", instance.pk, instance.customer)
