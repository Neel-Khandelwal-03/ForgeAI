"""ForgeAI Streamlit frontend.

    BACKEND_URL=http://localhost:8000 streamlit run frontend/streamlit_app.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

st.set_page_config(page_title="ForgeAI - The Agent That Builds Agents", page_icon="⚒️", layout="wide")

PAGES = Path(__file__).parent / "pages"
nav = st.navigation({
    "Factory": [
        st.Page(PAGES / "dashboard.py", title="Dashboard", icon="📊", default=True),
        st.Page(PAGES / "create_agent.py", title="Create Agent", icon="✨"),
        st.Page(PAGES / "generation.py", title="Agent Generation", icon="⚙️"),
    ],
    "Quality": [
        st.Page(PAGES / "evaluation.py", title="Evaluation", icon="🧪"),
        st.Page(PAGES / "optimization.py", title="Optimization", icon="🔁"),
        st.Page(PAGES / "report.py", title="Final Report", icon="📄"),
    ],
    "Use": [st.Page(PAGES / "playground.py", title="Agent Playground", icon="💬")],
})
nav.run()
