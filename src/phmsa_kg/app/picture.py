"""The picture of an answer: the records it rests on and the links between them, drawn in the visitor's browser by
`graph.js`. The data goes to the browser as data, never as HTML, and the page fetches nothing from anywhere else."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import streamlit as st

HERE = Path(__file__).parent
_draw = st.components.v2.component("phmsa_graph", html='<div class="graph"></div>', css=(HERE / "graph.css").read_text(),
                                   js=(HERE / "graph.js").read_text())


def render_graph(graph: dict[str, Any], key: str) -> None:
    if not graph.get("nodes"):
        st.caption("This answer cites no records that can be drawn.")
        return
    _draw(data={"nodes": graph["nodes"], "edges": graph["edges"]}, key=key)
