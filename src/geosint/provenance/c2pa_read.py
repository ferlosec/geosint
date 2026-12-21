"""C2PA manifest reading via c2pa-python."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SUPPORTED = {".jpg", ".jpeg", ".png", ".webp", ".tif", ".tiff", ".heic", ".avif", ".gif", ".mp4", ".mov"}


@dataclass
class C2PAInfo:
    present: bool = False
    generator: str = ""  # claim generator / software agent
    title: str = ""
    issuer: str = ""
    signed_at: str = ""
    validation: str = ""  # "valid", "invalid: ...", "unknown"
    actions: list[str] = field(default_factory=list)
    digital_source_types: list[str] = field(default_factory=list)
    agents: list[str] = field(default_factory=list)
    ingredients: int = 0
    error: str = ""

    @property
    def signed(self) -> bool:
        return self.present and bool(self.issuer)


def read(path: Path) -> C2PAInfo:
    if path.suffix.lower() not in SUPPORTED:
        return C2PAInfo()
    try:
        import c2pa
    except ImportError as exc:  # pragma: no cover - base dependency
        return C2PAInfo(error=f"c2pa unavailable: {exc}")
    try:
        with c2pa.Reader(str(path)) as reader:
            store = json.loads(reader.json())
    except Exception as exc:  # noqa: BLE001 - no manifest raises
        msg = str(exc)
        if "ManifestNotFound" in msg or "no JUMBF" in msg.lower() or "not found" in msg.lower():
            return C2PAInfo()
        return C2PAInfo(error=msg[:200])
    return parse_store(store)


def parse_store(store: dict[str, Any]) -> C2PAInfo:
    info = C2PAInfo(present=True)
    active = store.get("active_manifest")
    manifests = store.get("manifests") or {}
    m = manifests.get(active) if active else None
    if m is None and manifests:
        m = next(iter(manifests.values()))
    if m is None:
        return C2PAInfo()
    gens = []
    if m.get("claim_generator"):
        gens.append(str(m["claim_generator"]))
    for g in m.get("claim_generator_info") or []:
        if isinstance(g, dict) and g.get("name"):
            gens.append(" ".join(str(x) for x in (g.get("name"), g.get("version")) if x))
    info.title = str(m.get("title") or "")
    sig = m.get("signature_info") or {}
    info.issuer = str(sig.get("issuer") or sig.get("common_name") or "")
    info.signed_at = str(sig.get("time") or "")
    info.ingredients = len(m.get("ingredients") or [])
    for a in m.get("assertions") or []:
        label = str(a.get("label", ""))
        if label.startswith("c2pa.actions"):
            for act in (a.get("data") or {}).get("actions", []):
                info.actions.append(str(act.get("action", "")))
                dst = act.get("digitalSourceType")
                if dst:
                    info.digital_source_types.append(str(dst))
                agent = act.get("softwareAgent")
                if isinstance(agent, dict):
                    agent = " ".join(str(x) for x in (agent.get("name"), agent.get("version")) if x)
                if agent:
                    info.agents.append(str(agent))
                params = act.get("parameters") or {}
                if isinstance(params, dict) and params.get("description"):
                    info.agents.append(str(params["description"]))
    info.generator = " / ".join(dict.fromkeys(gens + info.agents))
    status = store.get("validation_status") or []
    errors = [s.get("code", "") for s in status if isinstance(s, dict) and not str(s.get("code", "")).endswith((".trusted", ".validated", ".match", ".success"))]
    vstate = store.get("validation_state")
    if vstate:
        info.validation = str(vstate).lower()
    elif errors:
        info.validation = "invalid: " + ", ".join(errors[:3])
    else:
        info.validation = "valid"
    return info
