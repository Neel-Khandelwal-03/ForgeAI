from __future__ import annotations

import plotly.graph_objects as go
import streamlit as st

from frontend.components import api, ui

ui.setup("ForgeAI", "The agent that builds agents - interview, ground, generate, test, optimise and ship with evidence.")

try:
    stats = api.get("/api/stats")
except api.APIError as exc:
    ui.show_error(exc)
    st.stop()

ui.kpi_row([
    ("Agents generated", str(stats["total_agents"]), "including public demos"),
    ("Factory runs", str(stats["total_runs"]), f"{stats['completed_runs']} completed"),
    ("Average final pass rate", ui.pct(stats["avg_final_score"]), "measured on generated eval sets"),
    ("Latest run", ui.pct(next((r["final_score"] for r in stats["recent_runs"] if r["final_score"] is not None), None)), "final pass rate"),
])
st.write("")

c1, c2, c3 = st.columns(3)
if c1.button("✨  Create a new agent", use_container_width=True, type="primary"):
    st.switch_page("pages/create_agent.py")
if c2.button("💬  Try a generated agent", use_container_width=True):
    st.switch_page("pages/playground.py")
if c3.button("📄  Read a quality report", use_container_width=True):
    st.switch_page("pages/report.py")

left, right = st.columns([3, 2])
with left:
    st.subheader("Recent factory runs")
    runs = stats["recent_runs"]
    if not runs:
        ui.empty_state("No runs yet", "Build your first agent from a brief and a few documents.")
    for r in runs:
        summ = r.get("summary") or {}
        name = summ.get("agent_name") or r["brief"][:70] + "…"
        score = f"{ui.pct(summ.get('initial_pass_rate'))} → <b>{ui.pct(r['final_score'])}</b>" if r["final_score"] is not None else r["stage"]
        st.markdown(f"<div class='fg-card'><h4>{name}</h4>{ui.status_badge(r['status'])} &nbsp; <span class='fg-muted'>{score} · "
                    f"{(r['created_at'] or '')[:16].replace('T', ' ')} · {r['run_id']}</span></div>", unsafe_allow_html=True)
with right:
    st.subheader("Latest evaluation scores")
    scored = [r for r in runs if r["final_score"] is not None][:8]
    if scored:
        names = [f"{((r.get('summary') or {}).get('agent_name') or 'Agent')[:20]} · {r['run_id'][-4:]}" for r in scored]
        init = [(r.get("summary") or {}).get("initial_pass_rate") for r in scored]
        fig = go.Figure()
        fig.add_bar(name="Initial", y=names, x=init, orientation="h", marker_color=ui.SERIES[1], marker=dict(cornerradius=4),
                    hovertemplate="%{y}<br>initial %{x:.0%}<extra></extra>")
        fig.add_bar(name="Final", y=names, x=[r["final_score"] for r in scored], orientation="h", marker_color=ui.SERIES[0],
                    marker=dict(cornerradius=4), hovertemplate="%{y}<br>final %{x:.0%}<extra></extra>")
        ui.style_fig(fig, height=110 + 56 * len(scored), y_pct=False)
        fig.update_xaxes(tickformat=".0%", range=[0, 1], showgrid=True, gridcolor=ui.GRID)
        fig.update_layout(barmode="group", bargap=0.3, bargroupgap=0.08)
        st.plotly_chart(fig, use_container_width=True)
    else:
        ui.empty_state("No scores yet", "Scores appear when a run finishes evaluation.")
    st.subheader("Recent agents")
    for a in stats["recent_agents"][:6]:
        tools = " ".join(f"<span class='fg-chip'>{t}</span>" for t in a["tools"]) or "<span class='fg-muted'>no tools</span>"
        st.markdown(f"<div class='fg-card'><h4>{a['name']} <span class='fg-muted'>v{a['version']}</span></h4>"
                    f"<div class='fg-muted'>{a['description'][:140]}</div><div style='margin-top:.4rem'>{tools} "
                    f"<span class='fg-muted'>· pass rate {ui.pct(a['final_score'])}</span></div></div>", unsafe_allow_html=True)
