from html import escape
from pathlib import Path

import streamlit as st

STYLE = Path(__file__).with_name("careeragent.css")


def icon(symbol: str) -> str:
    return f'<span class="ca-icon" aria-hidden="true">{escape(symbol)}</span>'


def apply_theme() -> None:
    st.html(STYLE)


def brand() -> None:
    st.html(
        f'<div class="ca-brand"><span class="ca-brand-mark">{icon("work")}</span>'
        '<span>CareerAgent</span></div>'
    )


def chip(label: str, tone: str = "neutral") -> str:
    return f'<span class="ca-chip ca-chip--{tone}">{escape(label)}</span>'


def metrics(items: list[tuple[str, str, int]]) -> None:
    cards = "".join(
        f'<div class="ca-metric"><dt>{icon(symbol)}<span>{escape(label)}</span></dt>'
        f'<dd>{value:,}</dd></div>'
        for symbol, label, value in items
    )
    st.html(f'<dl class="ca-metrics" aria-label="求职数据总览">{cards}</dl>')
