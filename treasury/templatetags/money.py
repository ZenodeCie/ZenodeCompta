from django import template
from django.utils import formats

register = template.Library()


@register.filter
def money(value):
    if value in (None, ""):
        return ""
    return formats.number_format(value, 2, use_l10n=True, force_grouping=True) + "\xa0€"
