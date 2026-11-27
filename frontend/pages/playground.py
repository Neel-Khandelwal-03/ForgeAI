from __future__ import annotations

import streamlit as st

from frontend.components import api, ui

ui.setup("Agent Playground", "Chat with any generated agent. The generic runner loads its real definition, knowledge base and tools.")

try:
    agents = api.get("/api/agents")["agents"]
except api.APIError as exc:
    ui.show_error(exc)
    st.stop()
if not agents:
    ui.empty_state("No agents yet", "Generate one on the Create Agent page.")
    st.stop()

ids = [a["agent_id"] for a in agents]
pre = st.session_state.get("play_agent")
agent_id = st.selectbox("Agent", ids, index=ids.index(pre) if pre in ids else 0,
                        format_func=lambda i: next(f"{a['name']} v{a['version']} · {ui.pct(a['final_score'])} pass rate" for a in agents if a["agent_id"] == i))
st.session_state["play_agent"] = agent_id
agent = next(a for a in agents if a["agent_id"] == agent_id)
hist_key = f"chat_{agent_id}"
st.session_state.setdefault(hist_key, [])
history = st.session_state[hist_key]

top = st.columns([4, 1])
top[0].markdown(f"<span class='fg-muted'>{agent['description']}</span><br>" + (" ".join(f"<span class='fg-chip'>{t}</span>" for t in agent["tools"]) or "<span class='fg-chip'>no tools</span>"),
                unsafe_allow_html=True)
if top[1].button("Clear chat", use_container_width=True):
    st.session_state[hist_key] = []
    st.rerun()

# Suggested probes from the agent's own generated eval set (answerable + one that must be refused).
suggestions: list[str] = []
if agent.get("run_id"):
    try:
        ds = api.artifact(agent["run_id"], "eval_dataset.json")
        ans = [c["question"] for c in ds["cases"] if c["category"] == "answerable"][:2]
        neg = [c["question"] for c in ds["cases"] if c["expect_refusal"]][:1]
        suggestions = ans + neg
    except api.APIError:
        pass
if suggestions and not history:
    st.caption("Try a question from its test set (the last one should be declined):")
    cols = st.columns(len(suggestions))
    for c, q in zip(cols, suggestions):
        if c.button(q[:70], use_container_width=True):
            st.session_state["pending_q"] = q
            st.rerun()

for turn in history:
    with st.chat_message(turn["role"]):
        st.markdown(turn["content"])
        meta = turn.get("meta")
        if meta:
            badges = []
            if meta["refused"]:
                badges.append("<span class='fg-badge fg-warn'>! Declined</span>")
            badges += [f"<span class='fg-chip'>📄 {c}</span>" for c in meta["citations"]]
            badges += [f"<span class='fg-chip'>🔧 {t['name']}</span>" for t in meta["tools_used"]]
            if badges:
                st.markdown(" ".join(badges), unsafe_allow_html=True)
            if meta.get("invalid_citations"):
                st.caption("Removed unverified citations: " + ", ".join(meta["invalid_citations"]))
            with st.expander("Evidence and tool calls"):
                for r in meta["retrieved"]:
                    st.markdown(f"**{r['doc_name']}** · score {r['score']:.2f}")
                    st.caption(r["preview"])
                for t in meta["tools_used"]:
                    st.code(f"{t['name']}({t['args']})\n{t['output']}", language=None)
                st.caption(f"Evidence gate: {meta['evidence_gate']} · {meta['latency_s']:.1f}s")

prompt = st.chat_input("Ask the agent…")
prompt = prompt or st.session_state.pop("pending_q", None)
if prompt:
    with st.chat_message("user"):
        st.markdown(prompt)
    with st.chat_message("assistant"):
        with st.spinner("Retrieving evidence and answering…"):
            try:
                resp = api.post(f"/api/agents/{agent_id}/chat", json={"message": prompt, "history": [{"role": t["role"], "content": t["content"]} for t in history[-8:]]}, timeout=180)
            except api.APIError as exc:
                ui.show_error(exc)
                st.stop()
    history.append({"role": "user", "content": prompt})
    history.append({"role": "assistant", "content": resp["answer"], "meta": resp})
    st.rerun()
