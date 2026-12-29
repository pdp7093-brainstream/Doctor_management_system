import html
import re


_INLINE_CODE_RE = re.compile(r'`([^`]+)`')
_LINK_RE = re.compile(r'\[([^\]]+)\]\((/[^)\s]+)\)')
_BOLD_RE = re.compile(r'\*\*(.+?)\*\*')
_ITALIC_RE = re.compile(r'(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)')
_ORDERED_RE = re.compile(r'^(\d+)\.\s+(.+)$')
_UNORDERED_RE = re.compile(r'^[-*]\s+(.+)$')
_HEADING_RE = re.compile(r'^(#{1,3})\s+(.+)$')


def _format_inline(text: str) -> str:
    """Escape HTML and apply inline bold, italic, links, and code formatting."""
    placeholders = []

    def _stash_code(match):
        placeholders.append(f'<code>{html.escape(match.group(1))}</code>')
        return f'\x00CODE{len(placeholders) - 1}\x00'

    text = _INLINE_CODE_RE.sub(_stash_code, text)
    text = html.escape(text)
    text = _LINK_RE.sub(r'<a href="\2" class="help-inline-link">\1</a>', text)
    text = _BOLD_RE.sub(r'<strong>\1</strong>', text)
    text = _ITALIC_RE.sub(r'<em>\1</em>', text)
    for idx, code_html in enumerate(placeholders):
        text = text.replace(f'\x00CODE{idx}\x00', code_html)
    return text


def _render_callout(kind: str, lines: list[str]) -> str:
    icon = 'bi-lightbulb-fill' if kind == 'tip' else 'bi-exclamation-triangle-fill'
    label = 'Tip' if kind == 'tip' else 'Warning'
    body = '<br>'.join(_format_inline(line) for line in lines if line.strip())
    return (
        f'<div class="help-callout help-callout-{kind}">'
        f'<i class="bi {icon} help-callout-icon" aria-hidden="true"></i>'
        f'<div class="help-callout-body">'
        f'<strong class="help-callout-label">{label}</strong>'
        f'<div>{body}</div>'
        f'</div>'
        f'</div>'
    )


def render_help_markdown(text: str) -> str:
    """Render simple Markdown (headings, numbered steps, lists, tip/warning boxes) to safe HTML."""
    if not text:
        return ''

    lines = text.replace('\r\n', '\n').replace('\r', '\n').split('\n')
    out: list[str] = []
    list_type: str | None = None  # 'ol' or 'ul'
    callout_kind: str | None = None
    callout_lines: list[str] = []
    paragraph_lines: list[str] = []

    def flush_paragraph():
        nonlocal paragraph_lines
        if paragraph_lines:
            joined = ' '.join(line.strip() for line in paragraph_lines)
            out.append(f'<p>{_format_inline(joined)}</p>')
            paragraph_lines = []

    def flush_list():
        nonlocal list_type
        if list_type:
            out.append(f'</{list_type}>')
            list_type = None

    def flush_callout():
        nonlocal callout_kind, callout_lines
        if callout_kind:
            out.append(_render_callout(callout_kind, callout_lines))
            callout_kind = None
            callout_lines = []

    i = 0
    while i < len(lines):
        raw = lines[i]
        stripped = raw.strip()

        # Fenced callout block: :::tip ... ::: or :::warning ... :::
        if callout_kind in ('tip', 'warning') and stripped == ':::':
            flush_callout()
            i += 1
            continue

        if callout_kind in ('tip', 'warning') and stripped != ':::':
            # Check if we are in a fenced block (handled until :::) vs blockquote
            callout_lines.append(stripped)
            i += 1
            continue

        if stripped in (':::tip', '::: tip'):
            flush_paragraph()
            flush_list()
            callout_kind = 'tip'
            callout_lines = []
            i += 1
            continue

        if stripped in (':::warning', '::: warning'):
            flush_paragraph()
            flush_list()
            callout_kind = 'warning'
            callout_lines = []
            i += 1
            continue

        # Blockquote style callouts: > [!TIP], > **Tip:** ..., Tip: ..., > [!WARNING], > **Warning:** ..., Warning: ...
        if stripped.startswith('>'):
            quote_text = stripped.lstrip('>').strip()
            lower_q = quote_text.lower()
            kind = None
            if lower_q.startswith('[!tip]') or lower_q.startswith('**tip:**') or lower_q.startswith('tip:'):
                kind = 'tip'
                quote_text = re.sub(r'^(\[!tip\]|\*\*tip:\*\*|tip:)\s*', '', quote_text, flags=re.I)
            elif lower_q.startswith('[!warning]') or lower_q.startswith('**warning:**') or lower_q.startswith('warning:'):
                kind = 'warning'
                quote_text = re.sub(r'^(\[!warning\]|\*\*warning:\*\*|warning:)\s*', '', quote_text, flags=re.I)

            if kind:
                flush_paragraph()
                flush_list()
                q_lines = [quote_text] if quote_text else []
                j = i + 1
                while j < len(lines) and lines[j].strip().startswith('>'):
                    q_lines.append(lines[j].strip().lstrip('>').strip())
                    j += 1
                out.append(_render_callout(kind, q_lines))
                i = j
                continue

        if stripped.lower().startswith(('tip:', '**tip:**')):
            flush_paragraph()
            flush_list()
            content = re.sub(r'^(\*\*tip:\*\*|tip:)\s*', '', stripped, flags=re.I)
            out.append(_render_callout('tip', [content]))
            i += 1
            continue

        if stripped.lower().startswith(('warning:', '**warning:**')):
            flush_paragraph()
            flush_list()
            content = re.sub(r'^(\*\*warning:\*\*|warning:)\s*', '', stripped, flags=re.I)
            out.append(_render_callout('warning', [content]))
            i += 1
            continue

        # Blank line
        if not stripped:
            flush_paragraph()
            flush_list()
            i += 1
            continue

        # Heading
        h_match = _HEADING_RE.match(stripped)
        if h_match:
            flush_paragraph()
            flush_list()
            level = min(len(h_match.group(1)) + 1, 4)  # h2..h4
            out.append(f'<h{level} class="help-heading">{_format_inline(h_match.group(2))}</h{level}>')
            i += 1
            continue

        # Ordered list (numbered steps)
        o_match = _ORDERED_RE.match(stripped)
        if o_match:
            flush_paragraph()
            if list_type != 'ol':
                flush_list()
                out.append('<ol class="help-steps">')
                list_type = 'ol'
            step_num = html.escape(o_match.group(1))
            step_body = _format_inline(o_match.group(2))
            out.append(f'<li><span class="help-step-num">{step_num}</span><span class="help-step-text">{step_body}</span></li>')
            i += 1
            continue

        # Unordered list
        u_match = _UNORDERED_RE.match(stripped)
        if u_match:
            flush_paragraph()
            if list_type != 'ul':
                flush_list()
                out.append('<ul class="help-list">')
                list_type = 'ul'
            out.append(f'<li>{_format_inline(u_match.group(1))}</li>')
            i += 1
            continue

        # Normal paragraph line
        flush_list()
        paragraph_lines.append(stripped)
        i += 1

    flush_paragraph()
    flush_list()
    flush_callout()
    return '\n'.join(out)
