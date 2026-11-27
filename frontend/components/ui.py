"""Shared look and feel: CSS, cards, badges, run picker, chart theme."""

from __future__ import annotations

from pathlib import Path

import plotly.graph_objects as go
import streamlit as st

from frontend.components import api

# Validated categorical order (dataviz reference palette, light mode) + reserved status colors.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
GOOD, CRITICAL, WARNING = "#0aac23", "#dc3c3d", "#fbb315"
TEXT, MUTED, GRID = "#191919", "#666666", "#ececec"

STATUS_STYLE = {
    "completed": ("✓", "Completed", "good"), "running": ("◐", "Running", "info"), "queued": ("…", "Queued", "info"),
    "paused": ("❚❚", "Paused", "neutral"), "awaiting_input": ("?", "Awaiting answers", "warn"),
    "awaiting_approval": ("!", "Awaiting approval", "warn"), "failed": ("✕", "Failed", "bad"), "interrupted": ("✕", "Interrupted", "bad"),
}


def setup(title: str, subtitle: str = "") -> None:
    css = (Path(__file__).resolve().parents[1] / "styles" / "theme.css").read_text()
    st.markdown(f"<style>{css}</style>", unsafe_allow_html=True)
    sidebar()
    st.markdown(f"<div class='fg-hero'><h1>{title}</h1><p>{subtitle}</p></div>", unsafe_allow_html=True)


def sidebar() -> None:
    with st.sidebar:
        h = api.health()
        if h:
            st.markdown(f"<div class='fg-side-ok'>● Backend online · {h.get('llm_provider')} / {h.get('llm_model')}</div>", unsafe_allow_html=True)
        else:
            st.markdown("<div class='fg-side-bad'>● Backend unreachable</div>", unsafe_allow_html=True)
            st.caption(f"{api.backend_url()} - free hosting may take ~1 min to wake up.")
        with st.expander("Workspace", expanded=False):
            if st.session_state.get("token"):
                st.caption("Your private workspace token (save it to come back later):")
                st.code(st.session_state["token"], language=None)
                if st.button("Forget token", use_container_width=True):
                    st.session_state.pop("token", None)
                    st.rerun()
            else:
                st.caption("You are browsing public demos. A private workspace is created when you build an agent.")
            pasted = st.text_input("Use an existing token", type="password", key="paste_token")
            if pasted and st.button("Use token", use_container_width=True):
                st.session_state["token"] = pasted.strip()
                st.rerun()


def status_badge(status: str) -> str:
    icon, label, kind = STATUS_STYLE.get(status, ("•", status, "neutral"))
    return f"<span class='fg-badge fg-{kind}'>{icon} {label}</span>"


def pass_badge(passed: bool) -> str:
    return "<span class='fg-badge fg-good'>✓ Pass</span>" if passed else "<span class='fg-badge fg-bad'>✕ Fail</span>"


def kpi(label: str, value: str, note: str = "") -> str:
    return f"<div class='fg-kpi'><div class='fg-kpi-label'>{label}</div><div class='fg-kpi-value'>{value}</div><div class='fg-kpi-note'>{note}</div></div>"


def kpi_row(items: list[tuple[str, str, str]]) -> None:
    cols = st.columns(len(items))
    for c, (label, value, note) in zip(cols, items):
        c.markdown(kpi(label, value, note), unsafe_allow_html=True)


def pct(x) -> str:
    return "–" if x is None else f"{float(x):.0%}"


def empty_state(title: str, body: str) -> None:
    st.markdown(f"<div class='fg-empty'><h4>{title}</h4><p>{body}</p></div>", unsafe_allow_html=True)


def show_error(exc: Exception) -> None:
    if isinstance(exc, api.APIError):
        st.error(exc.friendly(), icon="⚠️")
    else:
        st.error(f"Unexpected error: {exc}", icon="⚠️")


def run_picker(label: str = "Factory run", require: tuple[str, ...] = ()) -> dict | None:
    """Select a run (shared across pages via session state)."""
    try:
        runs = api.get("/api/runs?limit=100")["runs"]
    except api.APIError as exc:
        show_error(exc)
        return None
    if require:
        runs = [r for r in runs if r["status"] in require] or runs
    if not runs:
        empty_state("No factory runs yet", "Create an agent on the <b>Create Agent</b> page, or wait for the demo runs to be imported.")
        return None

    def name(r):
        agent = (r.get("summary") or {}).get("agent_name") or r["brief"][:50]
        return f"{agent} · {r['status']} · {r['run_id'][-6:]}"

    ids = [r["run_id"] for r in runs]
    current = st.session_state.get("run_id")
    idx = ids.index(current) if current in ids else 0
    chosen = st.selectbox(label, ids, index=idx, format_func=lambda i: name(next(r for r in runs if r["run_id"] == i)))
    st.session_state["run_id"] = chosen
    try:
        return api.get(f"/api/runs/{chosen}")
    except api.APIError as exc:
        show_error(exc)
        return None


def style_fig(fig: go.Figure, height: int = 320, y_pct: bool = True) -> go.Figure:
    fig.update_layout(
        height=height, margin=dict(l=8, r=8, t=78, b=8), paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Inter, system-ui, sans-serif", color=TEXT, size=13), hoverlabel=dict(bgcolor="white", font_color=TEXT),
        legend=dict(orientation="h", yanchor="bottom", y=1.0, xanchor="left", x=0, font=dict(color=MUTED)),
        bargap=0.35, title=dict(font=dict(size=14, color=TEXT), x=0, xanchor="left", y=0.98, yanchor="top", yref="container"),
    )
    fig.update_xaxes(showgrid=False, linecolor=GRID, tickfont=dict(color=MUTED))
    fig.update_yaxes(gridcolor=GRID, zeroline=False, tickfont=dict(color=MUTED), tickformat=".0%" if y_pct else None, rangemode="tozero")
    return fig


def category_bar(by_category: dict, title: str = "Pass rate by category") -> go.Figure:
    cats = list(by_category)
    rates = [by_category[c]["pass_rate"] for c in cats]
    labels = [f"{int(by_category[c]['passed'])}/{int(by_category[c]['n'])}" for c in cats]
    fig = go.Figure(go.Bar(x=[c.replace("_", " ") for c in cats], y=rates, marker_color=SERIES[0], text=labels, textposition="outside",
                           textfont=dict(color=MUTED), marker=dict(cornerradius=4),
                           hovertemplate="%{x}<br>pass rate %{y:.0%}<br>%{text} passed<extra></extra>"))
    fig.update_yaxes(range=[0, 1.12])
    return style_fig(fig.update_layout(title=title))
