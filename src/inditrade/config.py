"""Configuration loader with YAML support, minimal fallback parser, and env overrides."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


def _find_project_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "config" / "system.yaml").exists():
            return parent
    return Path.cwd()


PROJECT_ROOT = _find_project_root()


def _parse_scalar(val: str) -> Any:
    val = val.strip()
    if val == "" or val.lower() in ("null", "none", "~"):
        return None
    if val.lower() == "true":
        return True
    if val.lower() == "false":
        return False
    if val.startswith("[") and val.endswith("]"):
        inner = val[1:-1].strip()
        if not inner:
            return []
        return [_parse_scalar(p) for p in inner.split(",")]
    if (val.startswith('"') and val.endswith('"')) or (val.startswith("'") and val.endswith("'")):
        return val[1:-1]
    try:
        if "." in val:
            return float(val)
        return int(val)
    except ValueError:
        return val


def _minimal_yaml_load(text: str) -> Any:
    """Zero-dependency fallback parser covering the subset used in config/*.yaml."""
    lines: list[tuple[int, str]] = []
    for raw in text.splitlines():
        # Strip comments outside quotes
        in_single = in_double = False
        cleaned_chars = []
        for ch in raw:
            if ch == "'" and not in_double:
                in_single = not in_single
            elif ch == '"' and not in_single:
                in_double = not in_double
            elif ch == "#" and not in_single and not in_double:
                break
            cleaned_chars.append(ch)
        cleaned = "".join(cleaned_chars).rstrip()
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        lines.append((indent, cleaned.lstrip(" ")))

    def parse_block(idx: int, min_indent: int) -> tuple[Any, int]:
        if idx >= len(lines):
            return {}, idx
        indent, content = lines[idx]
        if content.startswith("- "):
            arr: list[Any] = []
            while idx < len(lines) and lines[idx][0] == indent and lines[idx][1].startswith("- "):
                item_text = lines[idx][1][2:].strip()
                idx += 1
                if ":" in item_text and not (item_text.startswith('"') or item_text.startswith("'")):
                    k, v = item_text.split(":", 1)
                    obj: dict[str, Any] = {}
                    v = v.strip()
                    if v == "":
                        if idx < len(lines) and lines[idx][0] > indent:
                            child, idx = parse_block(idx, indent + 1)
                            obj[k.strip()] = child
                        else:
                            obj[k.strip()] = None
                    else:
                        obj[k.strip()] = _parse_scalar(v)
                    while idx < len(lines) and lines[idx][0] > indent:
                        child_indent, child_content = lines[idx]
                        if child_content.startswith("- "):
                            break
                        ck, cv = child_content.split(":", 1)
                        cv = cv.strip()
                        idx += 1
                        if cv == "":
                            if idx < len(lines) and lines[idx][0] > child_indent:
                                sub, idx = parse_block(idx, child_indent + 1)
                                obj[ck.strip()] = sub
                            else:
                                obj[ck.strip()] = None
                        else:
                            obj[ck.strip()] = _parse_scalar(cv)
                    arr.append(obj)
                else:
                    arr.append(_parse_scalar(item_text))
            return arr, idx

        mapping: dict[str, Any] = {}
        while idx < len(lines) and lines[idx][0] >= min_indent:
            cur_indent, cur_content = lines[idx]
            if cur_indent < indent:
                break
            if cur_content.startswith("- "):
                break
            if ":" not in cur_content:
                idx += 1
                continue
            k, v = cur_content.split(":", 1)
            k = k.strip()
            v = v.strip()
            idx += 1
            if v == "":
                if idx < len(lines) and lines[idx][0] > cur_indent:
                    child, idx = parse_block(idx, cur_indent + 1)
                    mapping[k] = child
                else:
                    mapping[k] = None
            else:
                mapping[k] = _parse_scalar(v)
        return mapping, idx

    result, _ = parse_block(0, 0)
    return result


def load_yaml_file(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    try:
        import yaml  # type: ignore

        data = yaml.safe_load(text)
    except ImportError:
        data = _minimal_yaml_load(text)
    return data if isinstance(data, dict) else {}


def save_yaml_file(path: Path, data: dict[str, Any]) -> None:
    try:
        import yaml  # type: ignore

        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    except ImportError:
        path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def load_dotenv(env_path: Path | None = None) -> None:
    """Lightweight .env loader (does not override already-set env vars)."""
    path = env_path or (PROJECT_ROOT / ".env")
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


class EnvSettings(BaseModel):
    trading_mode: str = "PAPER"
    live_trading_approved: bool = False
    initial_capital_inr: float = 100000.0
    kite_api_key: str = ""
    kite_api_secret: str = ""
    kite_access_token: str = ""
    kite_user_id: str = ""
    kite_algo_id: str = "INDITRADE_AI_V1"
    kite_mcp_enabled: bool = False
    kite_mcp_url: str = "https://mcp.kite.trade/mcp"
    kite_mcp_bearer_token: str = ""
    llm_provider: str = "mock"
    llm_model: str = "gemini-2.5-flash"
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_max_daily_calls: int = 10
    llm_max_daily_tokens: int = 25000
    llm_max_daily_cost_usd: float = 0.15
    api_host: str = "0.0.0.0"
    api_port: int = 8080
    db_path: str = "data/inditrade.db"

    @classmethod
    def from_env(cls) -> "EnvSettings":
        load_dotenv()

        def _bool(name: str, default: bool) -> bool:
            raw = os.getenv(name)
            if raw is None:
                return default
            return raw.strip().lower() in ("1", "true", "yes", "on")

        return cls(
            trading_mode=os.getenv("TRADING_MODE", "PAPER").upper(),
            live_trading_approved=_bool("LIVE_TRADING_APPROVED", False),
            initial_capital_inr=float(os.getenv("INITIAL_CAPITAL_INR", "100000")),
            kite_api_key=os.getenv("KITE_API_KEY", ""),
            kite_api_secret=os.getenv("KITE_API_SECRET", ""),
            kite_access_token=os.getenv("KITE_ACCESS_TOKEN", ""),
            kite_user_id=os.getenv("KITE_USER_ID", ""),
            kite_algo_id=os.getenv("KITE_ALGO_ID", "INDITRADE_AI_V1"),
            kite_mcp_enabled=_bool("KITE_MCP_ENABLED", False),
            kite_mcp_url=os.getenv("KITE_MCP_URL", "https://mcp.kite.trade/mcp"),
            kite_mcp_bearer_token=os.getenv("KITE_MCP_BEARER_TOKEN", ""),
            llm_provider=os.getenv("LLM_PROVIDER", "mock").lower(),
            llm_model=os.getenv("LLM_MODEL", "gemini-2.5-flash"),
            llm_api_key=os.getenv("LLM_API_KEY", ""),
            llm_base_url=os.getenv("LLM_BASE_URL", ""),
            llm_max_daily_calls=int(os.getenv("LLM_MAX_DAILY_CALLS", "10")),
            llm_max_daily_tokens=int(os.getenv("LLM_MAX_DAILY_TOKENS", "25000")),
            llm_max_daily_cost_usd=float(os.getenv("LLM_MAX_DAILY_COST_USD", "0.15")),
            api_host=os.getenv("API_HOST", "0.0.0.0"),
            api_port=int(os.getenv("API_PORT", "8080")),
            db_path=os.getenv("DB_PATH", "data/inditrade.db"),
        )


class AppConfig(BaseModel):
    root_dir: Path = PROJECT_ROOT
    system: dict[str, Any] = Field(default_factory=dict)
    strategies: list[dict[str, Any]] = Field(default_factory=list)
    universe: list[dict[str, Any]] = Field(default_factory=list)
    env: EnvSettings = Field(default_factory=EnvSettings)

    model_config = {"arbitrary_types_allowed": True}

    @property
    def risk(self) -> dict[str, Any]:
        return self.system.get("capital_and_risk", {})

    @property
    def fees(self) -> dict[str, Any]:
        return self.system.get("zerodha_fees", {})

    @property
    def schedule(self) -> dict[str, Any]:
        return self.system.get("market_schedule_ist", {})

    @property
    def screener(self) -> dict[str, Any]:
        return self.system.get("screener", {})

    @property
    def llm_cfg(self) -> dict[str, Any]:
        return self.system.get("llm_governor", {})

    @property
    def promotion(self) -> dict[str, Any]:
        return self.system.get("promotion_gate", {})

    @property
    def db_file(self) -> Path:
        p = Path(self.env.db_path)
        if not p.is_absolute():
            p = self.root_dir / p
        p.parent.mkdir(parents=True, exist_ok=True)
        return p


def load_config(root_dir: Path | None = None) -> AppConfig:
    root = root_dir or PROJECT_ROOT
    sys_cfg = load_yaml_file(root / "config" / "system.yaml")
    strat_cfg = load_yaml_file(root / "config" / "strategies.yaml")
    uni_cfg = load_yaml_file(root / "config" / "universe.yaml")
    env = EnvSettings.from_env()
    return AppConfig(
        root_dir=root,
        system=sys_cfg,
        strategies=strat_cfg.get("strategies", []),
        universe=uni_cfg.get("symbols", []),
        env=env,
    )
