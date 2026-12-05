"""What an email says, and how it looks: plain text and HTML from one source.

Mail clients take only a small, old subset of HTML and CSS, so the layout is
tables with inline styles. The `<style>` block only adds the dark scheme,
for the clients that read it; the rest fall back to the light one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from html import escape


class Tone(StrEnum):
    GOOD = "good"
    WARN = "warn"
    BAD = "bad"
    INFO = "info"


# (label, light foreground, light tint, dark foreground, dark tint)
_TONES: dict[Tone, tuple[str, str, str, str, str]] = {
    Tone.GOOD: ("选上", "#047857", "#ecfdf5", "#6ee7b7", "#06281d"),
    Tone.WARN: ("提醒", "#b45309", "#fffbeb", "#fcd34d", "#2b1d05"),
    Tone.BAD: ("已停止", "#b91c1c", "#fef2f2", "#fca5a5", "#2d0f0f"),
    Tone.INFO: ("通知", "#1d4ed8", "#eff6ff", "#93c5fd", "#0f1b33"),
}

_FONT = (
    "-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC',"
    "'Hiragino Sans GB','Microsoft YaHei','Noto Sans CJK SC',sans-serif"
)


@dataclass(frozen=True, slots=True)
class Section:
    """A labelled list: the courses won, still wanted, or given up on."""

    label: str
    items: tuple[str, ...]
    tone: Tone = Tone.INFO


@dataclass(frozen=True, slots=True)
class Mail:
    title: str
    """The subject line and the headline."""
    tone: Tone = Tone.INFO
    body: tuple[str, ...] = ()
    facts: tuple[tuple[str, str], ...] = ()
    """(label, value) pairs, shown side by side."""
    sections: tuple[Section, ...] = ()
    table: tuple[tuple[str, str, str], ...] = ()
    """(course, requests, replies) rows."""
    label: str = ""
    """The tag above the headline; the tone's own word when empty."""

    def text(self) -> str:
        lines = [self.title]
        if self.body:
            lines += ["", *self.body]
        if self.facts:
            lines += ["", *(f"{label}：{value}" for label, value in self.facts)]
        for section in self.sections:
            lines += ["", f"{section.label}：", *(f"  {i}" for i in section.items)]
        if self.table:
            lines += ["", "每门课："]
            lines += [
                f"  {name}：{n} 个请求，{replies}" for name, n, replies in self.table
            ]
        return "\n".join(lines) + "\n"

    def html(self, at: datetime) -> str:
        blocks = [
            _pill(self.label or _TONES[self.tone][0], self.tone),
            _headline(self.title),
        ]
        blocks += [_paragraph(line) for line in self.body]
        if self.facts:
            blocks.append(_facts(self.facts))
        blocks += [_section(section) for section in self.sections]
        if self.table:
            blocks.append(_table(self.table))
        return _PAGE.format(
            title=escape(self.title),
            preheader=escape(self.body[0] if self.body else self.title),
            font=_FONT,
            accent=_TONES[self.tone][1],
            dark_accent=_TONES[self.tone][3],
            content="".join(blocks),
            footer=escape(f"rucourse · {at:%Y-%m-%d %H:%M}"),
            dark_tints="".join(
                f".pill-{tone.value}{{color:{d_fg}!important;"
                f"background:{d_tint}!important}}"
                f".tone-{tone.value}{{color:{d_fg}!important}}"
                for tone, (_, _, _, d_fg, d_tint) in _TONES.items()
            ),
        )


def _pill(label: str, tone: Tone) -> str:
    _, fg, tint, _, _ = _TONES[tone]
    return (
        f'<span class="pill-{tone.value}" style="display:inline-block;'
        f"padding:3px 10px;border-radius:999px;font-size:12px;font-weight:600;"
        f'letter-spacing:.02em;color:{fg};background:{tint};">{escape(label)}</span>'
    )


def _headline(title: str) -> str:
    return (
        '<h1 class="ink" style="margin:14px 0 6px;font-size:22px;line-height:1.35;'
        f'font-weight:650;color:#0b0f19;">{escape(title)}</h1>'
    )


def _paragraph(text: str) -> str:
    return (
        '<p class="soft" style="margin:10px 0 0;font-size:15px;line-height:1.7;'
        f'color:#3f4654;">{escape(text)}</p>'
    )


def _facts(facts: tuple[tuple[str, str], ...]) -> str:
    """Equal tiles in a row, a small gap between them."""
    width = f"{100 // len(facts)}%"
    last = len(facts) - 1
    cells = "".join(
        f'<td width="{width}" valign="top" style="padding:0 '
        f'{0 if i == last else 4}px 0 {0 if i == 0 else 4}px;">'
        '<div class="tile" style="padding:12px 14px;background:#f6f7f9;'
        'border-radius:10px;">'
        '<div class="mute" style="font-size:12px;color:#6b7280;">'
        f"{escape(label)}</div>"
        '<div class="ink" style="margin-top:4px;font-size:17px;font-weight:600;'
        f'color:#0b0f19;">{escape(value)}</div></div></td>'
        for i, (label, value) in enumerate(facts)
    )
    return (
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        'style="margin-top:20px;table-layout:fixed;">'
        f"<tr>{cells}</tr></table>"
    )


def _section(section: Section) -> str:
    _, fg, _, _, _ = _TONES[section.tone]
    rows = "".join(
        '<tr><td class="line ink" style="padding:9px 0;border-top:1px solid #eceef2;'
        f'font-size:15px;color:#0b0f19;">{escape(item)}</td></tr>'
        for item in section.items
    )
    return (
        f'<div class="tone-{section.tone.value}" style="margin-top:22px;'
        "font-size:12px;font-weight:600;letter-spacing:.04em;"
        f'color:{fg};">{escape(section.label)}</div>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="margin-top:6px;">{rows}</table>'
    )


def _table(rows: tuple[tuple[str, str, str], ...]) -> str:
    head = "".join(
        '<th class="mute" align="left" style="padding:0 0 8px;font-size:12px;'
        f'font-weight:600;color:#6b7280;">{escape(h)}</th>'
        for h in ("课程", "请求", "回复")
    )
    body = "".join(
        '<tr><td class="line ink" style="padding:9px 12px 9px 0;border-top:1px solid '
        f'#eceef2;font-size:14px;color:#0b0f19;">{escape(name)}</td>'
        '<td class="line ink" style="padding:9px 12px 9px 0;border-top:1px solid '
        "#eceef2;font-size:14px;color:#0b0f19;font-variant-numeric:tabular-nums;"
        f'white-space:nowrap;">{escape(requests)}</td>'
        '<td class="line soft" style="padding:9px 0;border-top:1px solid #eceef2;'
        f'font-size:13px;color:#3f4654;">{escape(replies)}</td></tr>'
        for name, requests, replies in rows
    )
    return (
        '<div class="mute" style="margin-top:26px;font-size:12px;font-weight:600;'
        'letter-spacing:.04em;color:#6b7280;">每门课</div>'
        '<table role="presentation" width="100%" cellpadding="0" cellspacing="0" '
        f'style="margin-top:10px;"><tr>{head}</tr>{body}</table>'
    )


_PAGE = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark">
<meta name="supported-color-schemes" content="light dark">
<title>{title}</title>
<style>
@media (prefers-color-scheme: dark) {{
  .page{{background:#0b0d12!important}}
  .card{{background:#14171f!important;border-color:#262b36!important}}
  .ink{{color:#f3f4f6!important}}
  .soft{{color:#c4c9d4!important}}
  .mute{{color:#8b93a3!important}}
  .tile{{background:#1b1f29!important}}
  .line{{border-color:#262b36!important}}
  .bar{{background:{dark_accent}!important}}
  {dark_tints}
}}
</style></head>
<body class="page" style="margin:0;padding:0;background:#f3f4f6;">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;">{preheader}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"
 class="page" style="background:#f3f4f6;"><tr><td align="center"
 style="padding:32px 16px;font-family:{font};">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0"
 class="card" style="max-width:560px;background:#ffffff;border:1px solid #e5e7eb;
 border-radius:16px;overflow:hidden;">
<tr><td class="bar" style="height:4px;background:{accent};font-size:0;
 line-height:0;">&nbsp;</td></tr>
<tr><td style="padding:28px 28px 30px;">{content}</td></tr>
</table>
<div class="mute" style="margin-top:16px;font-size:12px;color:#9ca3af;">{footer}</div>
</td></tr></table>
</body></html>
"""
