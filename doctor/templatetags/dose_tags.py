from django import template
from django.utils.html import format_html, format_html_join

from medicine.doses import FRACTIONS

register = template.Library()


@register.filter
def dose_fractions(value):
    """Keep dose labels as escaped text, enlarging only the fraction glyphs."""
    text = str(value or '')
    return format_html_join('', '{}', (
        (format_html('<span class="frac">{}</span>', char) if char in FRACTIONS else char,)
        for char in text
    ))
