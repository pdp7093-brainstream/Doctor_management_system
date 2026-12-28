from dataclasses import dataclass

BODY_TOP_MM = 127.0
BODY_BOTTOM_MM = 270.0
BODY_HEIGHT_MM = BODY_BOTTOM_MM - BODY_TOP_MM  # 143.0 mm
BACK_BODY_TOP_MM = 12.0
BACK_BODY_BOTTOM_MM = 285.0
BACK_BODY_SIDE_MM = 11.0
BACK_BODY_HEIGHT_MM = BACK_BODY_BOTTOM_MM - BACK_BODY_TOP_MM  # 273.0 mm
ENTRY_GAP_MM = 3.0  # Matches .cf-box { margin-bottom: 3mm; }
FIT_TOLERANCE_MM = 1.0


def page_limits(page, back_settings=None):
    """Return (body_top_mm, body_bottom_mm, body_side_mm) for a CaseFilePage."""
    if getattr(page, 'side', 'front') == 'back' and not getattr(page, 'is_legacy', False):
        if back_settings:
            top = float(back_settings.get('top_mm', BACK_BODY_TOP_MM))
            bottom = float(back_settings.get('bottom_mm', BACK_BODY_BOTTOM_MM))
            side = float(back_settings.get('side_mm', BACK_BODY_SIDE_MM))
        else:
            top, bottom, side = BACK_BODY_TOP_MM, BACK_BODY_BOTTOM_MM, BACK_BODY_SIDE_MM
        return top, bottom, side
    return BODY_TOP_MM, BODY_BOTTOM_MM, BACK_BODY_SIDE_MM


def next_page_spec(pages):
    """Return (page_number, sheet_number, side) for the next page after `pages`.

    Sheet 1 front = page 1, Sheet 1 back = page 2, Sheet 2 front = page 3, etc.
    Legacy pages are fronts only; their backs are never used.
    """
    items = list(pages)
    if not items:
        return 1, 1, 'front'
    last = max(items, key=lambda p: p.page_number)
    if not getattr(last, 'is_legacy', False) and getattr(last, 'side', 'front') == 'front':
        return last.page_number + 1, last.sheet_number, 'back'
    return last.page_number + 1, last.sheet_number + 1, 'front'


def entry_height_mm(entry, entry_heights=None):
    """Return the best known A4-scale height in mm for a CaseFileEntry."""
    if entry_heights and entry.visit_id in entry_heights:
        val = float(entry_heights[entry.visit_id])
        return max(0.0, val)
    if entry.printed_at and entry.printed_top_mm is not None and entry.printed_bottom_mm is not None:
        return max(0.0, float(entry.printed_bottom_mm) - float(entry.printed_top_mm))
    if entry.measured_height_mm is not None:
        return max(0.0, float(entry.measured_height_mm))
    return None


@dataclass
class EntryLayout:
    entry_id: int
    visit_id: int
    printed: bool
    top_mm: float
    bottom_mm: float
    height_mm: float
    height_known: bool
    body_origin_mm: float = BODY_TOP_MM

    @property
    def body_top_mm(self):
        return self.top_mm - self.body_origin_mm

    def to_dict(self):
        return {
            'entry_id': self.entry_id,
            'id': self.visit_id,
            'printed': self.printed,
            'top_mm': round(self.top_mm, 3),
            'bottom_mm': round(self.bottom_mm, 3),
            'height_mm': round(self.height_mm, 3),
            'body_top_mm': round(self.body_top_mm, 3),
            'height_known': self.height_known,
        }


@dataclass
class PageLayout:
    entries: list
    printed_until_mm: float | None
    used_mm: float
    remaining_mm: float
    has_all_heights: bool
    body_top_mm: float = BODY_TOP_MM
    body_bottom_mm: float = BODY_BOTTOM_MM
    body_height_mm: float = BODY_HEIGHT_MM
    body_side_mm: float = BACK_BODY_SIDE_MM
    side: str = 'front'
    sheet_number: int = 1
    is_legacy: bool = False
    gap_mm: float = ENTRY_GAP_MM
    tolerance_mm: float = FIT_TOLERANCE_MM

    @property
    def used_fraction(self):
        return self.used_mm / self.body_height_mm if self.body_height_mm else 0.0

    @property
    def used_pct(self):
        return min(100, round(self.used_fraction * 100))

    @property
    def printed_entries(self):
        return [e for e in self.entries if e.printed]

    @property
    def new_entries(self):
        return [e for e in self.entries if not e.printed]

    def by_visit_id(self):
        return {e.visit_id: e for e in self.entries}

    def fits(self, new_entries=None):
        """Return True if the page (or printed entries + given new_entries) fits within body + tolerance."""
        if new_entries is None:
            if not self.entries:
                return True
            return self.entries[-1].bottom_mm <= self.body_bottom_mm + self.tolerance_mm

        items = list(new_entries)
        if not items:
            return True
        cursor = (
            self.printed_until_mm + self.gap_mm
            if self.printed_until_mm is not None
            else self.body_top_mm
        )
        last_bottom = cursor
        for item in items:
            if isinstance(item, (int, float)):
                h = max(0.0, float(item))
            elif isinstance(item, EntryLayout):
                h = max(0.0, float(item.height_mm))
            else:
                h = entry_height_mm(item) or 0.0
            last_bottom = cursor + h
            cursor = last_bottom + self.gap_mm
        return last_bottom <= self.body_bottom_mm + self.tolerance_mm

    def to_dict(self):
        new_items = self.new_entries
        fits_new = self.fits(new_items) if new_items else self.fits()
        return {
            'side': self.side,
            'sheet_number': self.sheet_number,
            'is_legacy': self.is_legacy,
            'body_top_mm': self.body_top_mm,
            'body_bottom_mm': self.body_bottom_mm,
            'body_height_mm': self.body_height_mm,
            'body_side_mm': self.body_side_mm,
            'gap_mm': self.gap_mm,
            'tolerance_mm': self.tolerance_mm,
            'entries': [e.to_dict() for e in self.entries],
            'printed_until_mm': round(self.printed_until_mm, 3) if self.printed_until_mm is not None else None,
            'used_mm': round(self.used_mm, 3),
            'remaining_mm': round(self.remaining_mm, 3),
            'used_fraction': round(self.used_fraction, 6),
            'used_pct': self.used_pct,
            'fits': fits_new,
            'has_all_heights': self.has_all_heights,
        }


def entry_order_key(entry):
    """Canonical order key for a CaseFileEntry.

    Printed entries come first in paper order (printed_top_mm ascending).
    Unprinted entries follow in saved manual order (position ascending);
    entries without a position fall back to visit date ascending.
    """
    is_printed = bool(entry.printed_at)
    visit = getattr(entry, 'visit', None)
    appt = getattr(visit, 'appointment', None) if visit else None
    day = getattr(appt, 'appointment_date', None) if appt else None
    slot = getattr(appt, 'time_slot', None) if appt else None
    has_pos = not is_printed and entry.position is not None
    return (
        0 if is_printed else 1,
        (entry.printed_top_mm if entry.printed_top_mm is not None else float('inf')) if is_printed else 0,
        entry.printed_at.timestamp() if is_printed else 0,
        0 if has_pos else 1,
        entry.position if has_pos else 0,
        day is None,
        day.isoformat() if day else '',
        slot is None,
        str(slot) if slot is not None else '',
        entry.visit_id,
    )


def ordered_page_entries(page):
    """Return page entries in canonical stacked order: printed first (by printed_top_mm), then unprinted."""
    entries = list(page.entries.select_related('visit__appointment').all())
    entries.sort(key=entry_order_key)
    return entries


def layout_page(page, entry_heights=None, back_settings=None):
    """Single source of truth for case file page layout in millimetres.

    Stacks printed entries first (from the side's body_top_mm with ENTRY_GAP_MM),
    then unprinted entries below them with the same gap, using A4-measured heights.
    Front: 127–270 mm (letterhead). Back: configurable (default 12–285 mm, plain).
    """
    body_top_mm, body_bottom_mm, body_side_mm = page_limits(page, back_settings=back_settings)
    body_height_mm = body_bottom_mm - body_top_mm
    side = getattr(page, 'side', 'front')
    sheet_number = getattr(page, 'sheet_number', page.page_number)
    is_legacy = bool(getattr(page, 'is_legacy', False))

    entries = ordered_page_entries(page)
    laid_out = []
    cursor = body_top_mm
    printed_until_mm = None
    has_all_heights = True

    for entry in entries:
        h = entry_height_mm(entry, entry_heights=entry_heights)
        known = h is not None
        if not known:
            has_all_heights = False
            h = 0.0
        top = cursor
        bottom = top + h
        laid_out.append(EntryLayout(
            entry_id=entry.pk,
            visit_id=entry.visit_id,
            printed=bool(entry.printed_at),
            top_mm=top,
            bottom_mm=bottom,
            height_mm=h,
            height_known=known,
            body_origin_mm=body_top_mm,
        ))
        if entry.printed_at:
            printed_until_mm = bottom
        cursor = bottom + ENTRY_GAP_MM

    if laid_out:
        last_bottom = laid_out[-1].bottom_mm
        used_mm = max(0.0, last_bottom - body_top_mm)
        remaining_mm = body_bottom_mm - last_bottom
    else:
        used_mm = 0.0
        remaining_mm = body_height_mm

    return PageLayout(
        entries=laid_out,
        printed_until_mm=printed_until_mm,
        used_mm=used_mm,
        remaining_mm=remaining_mm,
        has_all_heights=has_all_heights,
        body_top_mm=body_top_mm,
        body_bottom_mm=body_bottom_mm,
        body_height_mm=body_height_mm,
        body_side_mm=body_side_mm,
        side=side,
        sheet_number=sheet_number,
        is_legacy=is_legacy,
    )
