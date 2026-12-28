from django import template

from ..models import DAY_NAMES, Period, fmt_minutes

register = template.Library()


@register.filter
def minutes(value):
    return fmt_minutes(value)


@register.filter
def x100(value):
    """Credit stored in hundredths of a minute -> exact text."""
    if value is None or value == "":
        value = 0
    whole, frac = divmod(int(value), 100)
    return fmt_minutes(whole) if frac == 0 else f"{fmt_minutes(whole)} + {frac}/100 min"


@register.filter
def x100_int(value):
    if value is None or value == "":
        value = 0
    whole, frac = divmod(int(value), 100)
    return str(whole) if frac == 0 else f"{whole}.{frac:02d}"


@register.filter
def dayname(value):
    try:
        return DAY_NAMES[int(value)]
    except (ValueError, IndexError, TypeError):
        return value


@register.filter
def hhmm(value):
    return Period.hhmm(int(value))


@register.filter
def get(d, key):
    try:
        return d.get(key)
    except AttributeError:
        return None
