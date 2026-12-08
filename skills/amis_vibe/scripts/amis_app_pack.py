"""Self-contained AMIS Feature Pack store, .amispack.zip bundler, runner, and shortcut installer (stdlib only)."""
from __future__ import annotations

import importlib.util
import inspect
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union
import zipfile

_SCRIPTS_DIR = str(Path(__file__).resolve().parent)
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import amis_rpa  # noqa: E402

BUNDLE_FORMAT = "amis_app_bundle"
BUNDLE_VERSION = 1
MAX_BUNDLE_UNCOMPRESSED_BYTES = 20 * 1024 * 1024
MAX_BUNDLE_ENTRIES = 200
VALID_FIELD_TYPES = frozenset({"text", "int", "float", "number", "bool", "select", "date"})
VALID_RESULT_VIEWS = frozenset({"copy_list", "table", "cards", "json", "custom"})


def _now_iso() -> str:
    return amis_rpa._now_iso()


def _safe_pack_id(pack_id: str, *, command: str = "app") -> str:
    try:
        return amis_rpa._safe_name(str(pack_id or "").strip())
    except ValueError as exc:
        raise amis_rpa.ProtocolError(f"Invalid pack id: {pack_id!r}", code="usage", command=command) from exc


def _coerce_field_value(val: Any, spec: Mapping[str, Any]) -> Any:
    ftype = str(spec.get("type", "text")).lower()
    if val is None:
        return None
    if ftype == "int":
        if isinstance(val, bool):
            raise ValueError("expected int, got bool")
        if isinstance(val, int):
            return val
        s = str(val).strip()
        if not s:
            return None
        return int(s)
    if ftype in ("float", "number"):
        if isinstance(val, bool):
            raise ValueError("expected number, got bool")
        if isinstance(val, (int, float)):
            return float(val)
        s = str(val).strip()
        if not s:
            return None
        return float(s)
    if ftype == "bool":
        if isinstance(val, bool):
            return val
        low = str(val).strip().lower()
        if low in ("1", "true", "yes", "y", "on"):
            return True
        if low in ("0", "false", "no", "n", "off"):
            return False
        raise ValueError(f"Invalid boolean literal: {val!r}")
    if ftype == "select":
        s = str(val)
        opts = spec.get("options") or []
        valid_vals = [str(o.get("value", o) if isinstance(o, Mapping) else o) for o in opts]
        if valid_vals and s not in valid_vals:
            raise ValueError(f"Value {s!r} must be one of {valid_vals}")
        return s
    return str(val)


def _is_missing_required(val: Any) -> bool:
    if val is None:
        return True
    if isinstance(val, str) and not val.strip():
        return True
    return False


def validate_manifest(manifest: Mapping[str, Any]) -> Tuple[Dict[str, Any], List[str]]:
    """Validate and normalize a feature pack manifest.json."""
    if not isinstance(manifest, Mapping):
        raise amis_rpa.ProtocolError("manifest.json must be a JSON object", code="usage", command="app")

    pack_id = _safe_pack_id(str(manifest.get("id", "")))
    name = str(manifest.get("name", "")).strip()
    if not name:
        raise amis_rpa.ProtocolError("manifest.name is required", code="usage", command="app")

    read_only = bool(manifest.get("read_only", True))
    screen_codes = [str(x).strip() for x in (manifest.get("screen_codes") or []) if str(x).strip()]
    warnings: List[str] = []

    seen_fields: set[str] = set()

    def _norm_fields(raw_list: Any, section: str) -> List[Dict[str, Any]]:
        if raw_list is None:
            return []
        if not isinstance(raw_list, Sequence) or isinstance(raw_list, (str, bytes)):
            raise amis_rpa.ProtocolError(f"manifest.{section} must be a list", code="usage", command="app")
        out: List[Dict[str, Any]] = []
        for idx, item in enumerate(raw_list):
            if not isinstance(item, Mapping):
                raise amis_rpa.ProtocolError(f"manifest.{section}[{idx}] must be an object", code="usage", command="app")
            fname = str(item.get("name", "")).strip()
            if not fname or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", fname):
                raise amis_rpa.ProtocolError(
                    f"manifest.{section}[{idx}].name must be a valid Python identifier: {fname!r}",
                    code="usage",
                    command="app",
                )
            if fname in seen_fields:
                raise amis_rpa.ProtocolError(
                    f"Duplicate field name across inputs/settings: {fname!r}",
                    code="usage",
                    command="app",
                )
            seen_fields.add(fname)
            ftype = str(item.get("type", "text")).strip().lower()
            if ftype not in VALID_FIELD_TYPES:
                raise amis_rpa.ProtocolError(
                    f"Unsupported field type {ftype!r} for {fname!r}",
                    code="usage",
                    command="app",
                )
            field_obj: Dict[str, Any] = {
                "name": fname,
                "label": str(item.get("label") or fname),
                "type": ftype,
                "required": bool(item.get("required", False)),
            }
            if "default" in item:
                field_obj["default"] = item["default"]
            if "placeholder" in item:
                field_obj["placeholder"] = str(item["placeholder"])
            if "help" in item:
                field_obj["help"] = str(item["help"])
            if "options" in item:
                field_obj["options"] = list(item["options"] or [])
            if "min" in item:
                field_obj["min"] = item["min"]
            if "max" in item:
                field_obj["max"] = item["max"]
            out.append(field_obj)
        return out

    inputs = _norm_fields(manifest.get("inputs"), "inputs")
    settings = _norm_fields(manifest.get("settings"), "settings")
    if len(inputs) > 3:
        warnings.append(
            f"inputs가 {len(inputs)}개입니다. 사용자 단순화를 위해 자주 바꾸지 않는 옵션은 settings 서랍으로 이동하는 것을 권장합니다."
        )

    rv_raw = manifest.get("result_view") or {"type": "json"}
    if not isinstance(rv_raw, Mapping):
        raise amis_rpa.ProtocolError("manifest.result_view must be an object", code="usage", command="app")
    rv_type = str(rv_raw.get("type", "json")).strip().lower()
    if rv_type not in VALID_RESULT_VIEWS:
        raise amis_rpa.ProtocolError(f"Unsupported result_view.type: {rv_type!r}", code="usage", command="app")
    result_view = dict(rv_raw)
    result_view["type"] = rv_type

    normalized: Dict[str, Any] = {
        "schema_version": int(manifest.get("schema_version", 1)),
        "id": pack_id,
        "name": name,
        "version": str(manifest.get("version", "1.0.0")),
        "author": str(manifest.get("author", "")),
        "description": str(manifest.get("description", "")),
        "screen_codes": screen_codes,
        "read_only": read_only,
        "side_effects": str(manifest.get("side_effects", "")),
        "action_label": str(manifest.get("action_label") or "실행"),
        "inputs": inputs,
        "settings": settings,
        "result_view": result_view,
    }
    return normalized, warnings


class AppPackStore:
    """Manages ~/.amis_rpa/local/apps/<pack_id>/, user_prefs.json, and .amispack.zip bundles."""

    def __init__(self, root: Union[str, os.PathLike, None] = None) -> None:
        self.recipes = amis_rpa.RecipeStore(root)
        self.root = self.recipes.root
        self.apps_dir = self.root / "apps"
        self.app_host_dir = self.root / "app_host"
        self.prefs_file = self.root / "user_prefs.json"
        self.state_file = self.root / "app_host.json"

    def ensure_dirs(self) -> None:
        self.recipes.ensure_dirs()
        self.apps_dir.mkdir(parents=True, exist_ok=True)
        self.app_host_dir.mkdir(parents=True, exist_ok=True)

    def pack_dir(self, pack_id: str) -> Path:
        return self.apps_dir / _safe_pack_id(pack_id)

    def _load_all_prefs(self) -> Dict[str, Dict[str, Any]]:
        if not self.prefs_file.is_file():
            return {}
        try:
            data = json.loads(self.prefs_file.read_text(encoding="utf-8"))
            return dict(data.get("packs", {})) if isinstance(data, Mapping) else {}
        except Exception:
            return {}

    def _save_all_prefs(self, packs_prefs: Mapping[str, Mapping[str, Any]]) -> None:
        self.ensure_dirs()
        self.prefs_file.write_text(
            json.dumps({"version": 1, "packs": packs_prefs}, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def get_prefs(self, pack_id: str) -> Dict[str, Any]:
        pid = _safe_pack_id(pack_id)
        return dict(self._load_all_prefs().get(pid, {}))

    def set_prefs(self, pack_id: str, values: Mapping[str, Any]) -> Dict[str, Any]:
        pack = self.get_pack(pack_id)
        manifest = pack["manifest"]
        allowed = {f["name"]: f for f in manifest.get("settings", [])}
        cleaned: Dict[str, Any] = {}
        for k, v in values.items():
            if k not in allowed:
                continue
            try:
                coerced = _coerce_field_value(v, allowed[k])
            except ValueError as exc:
                raise amis_rpa.ProtocolError(f"설정 '{k}' 값이 올바르지 않습니다: {exc}", code="usage", command="app") from exc
            if coerced is not None:
                cleaned[k] = coerced
        all_prefs = self._load_all_prefs()
        existing = dict(all_prefs.get(manifest["id"], {}))
        existing.update(cleaned)
        all_prefs[manifest["id"]] = existing
        self._save_all_prefs(all_prefs)
        return existing

    def validate_pack_contents(
        self,
        manifest_raw: Mapping[str, Any],
        recipe_code: str,
        *,
        custom_view_html: Optional[str] = None,
    ) -> Dict[str, Any]:
        manifest, m_warnings = validate_manifest(manifest_raw)
        code_report = self.recipes.validate_recipe_code(
            recipe_code,
            read_only=manifest["read_only"],
            allow_phi_check=True,
        )
        warnings = list(m_warnings) + list(code_report.get("warnings", []))
        if manifest["result_view"]["type"] == "custom" and not custom_view_html:
            warnings.append("result_view.type이 'custom'이지만 custom_view.html이 비어 있습니다.")
        return {
            "ok": bool(code_report["ok"]),
            "manifest": manifest,
            "code_report": code_report,
            "warnings": warnings,
        }

    def validate_pack_dir(self, pack_path: Union[str, os.PathLike]) -> Dict[str, Any]:
        pdir = Path(pack_path)
        m_file = pdir / "manifest.json"
        r_file = pdir / "recipe.py"
        if not m_file.is_file():
            raise FileNotFoundError(f"manifest.json not found in {pdir}")
        if not r_file.is_file():
            raise FileNotFoundError(f"recipe.py not found in {pdir}")
        manifest_raw = json.loads(m_file.read_text(encoding="utf-8"))
        code = r_file.read_text(encoding="utf-8")
        c_file = pdir / "custom_view.html"
        custom_html = c_file.read_text(encoding="utf-8") if c_file.is_file() else None
        out = self.validate_pack_contents(manifest_raw, code, custom_view_html=custom_html)
        out["path"] = str(pdir)
        return out

    def save_pack(
        self,
        manifest: Mapping[str, Any],
        recipe_code: str,
        *,
        locators: Optional[Mapping[str, Any]] = None,
        custom_view: Optional[str] = None,
    ) -> Path:
        validated = self.validate_pack_contents(manifest, recipe_code, custom_view_html=custom_view)
        norm_manifest = validated["manifest"]
        if not validated["ok"]:
            raise amis_rpa.ProtocolError("Pack recipe must define top-level `def run(amis, ...)`", code="usage", command="app")

        self.ensure_dirs()
        pdir = self.pack_dir(norm_manifest["id"])
        pdir.mkdir(parents=True, exist_ok=True)
        (pdir / "manifest.json").write_text(json.dumps(norm_manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (pdir / "recipe.py").write_text(recipe_code.rstrip() + "\n", encoding="utf-8")

        loc_data = self._collect_locators_for_manifest(norm_manifest, extra=locators)
        if loc_data:
            (pdir / "locators.json").write_text(json.dumps(loc_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        elif (pdir / "locators.json").is_file():
            (pdir / "locators.json").unlink()

        if custom_view is not None:
            (pdir / "custom_view.html").write_text(custom_view, encoding="utf-8")
        elif (pdir / "custom_view.html").is_file() and norm_manifest["result_view"]["type"] != "custom":
            (pdir / "custom_view.html").unlink()
        return pdir

    def _collect_locators_for_manifest(
        self,
        manifest: Mapping[str, Any],
        *,
        existing_dir: Optional[Path] = None,
        extra: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        merged: Dict[str, Dict[str, Any]] = {}
        if existing_dir is not None and (existing_dir / "locators.json").is_file():
            try:
                old = json.loads((existing_dir / "locators.json").read_text(encoding="utf-8"))
                if isinstance(old, Mapping):
                    for sc, entries in old.items():
                        if isinstance(entries, Mapping):
                            merged[str(sc)] = dict(entries)
            except Exception:
                pass
        for sc in manifest.get("screen_codes", []):
            stored = self.recipes.list_locators(sc).get(sc)
            if isinstance(stored, Mapping) and stored:
                merged.setdefault(sc, {}).update(stored)
        if extra:
            for sc, entries in extra.items():
                if isinstance(entries, Mapping):
                    merged.setdefault(str(sc), {}).update(entries)
        return merged

    def get_pack(self, pack_id: str) -> Dict[str, Any]:
        pid = _safe_pack_id(pack_id)
        pdir = self.pack_dir(pid)
        m_file = pdir / "manifest.json"
        r_file = pdir / "recipe.py"
        if not m_file.is_file() or not r_file.is_file():
            raise FileNotFoundError(f"App pack not found: {pid}")
        manifest_raw = json.loads(m_file.read_text(encoding="utf-8"))
        manifest, warnings = validate_manifest(manifest_raw)
        prefs = self.get_prefs(pid)
        effective_settings: Dict[str, Any] = {}
        for s in manifest.get("settings", []):
            if "default" in s:
                effective_settings[s["name"]] = s["default"]
        effective_settings.update(prefs)
        c_file = pdir / "custom_view.html"
        return {
            "id": pid,
            "path": str(pdir),
            "manifest": manifest,
            "prefs": prefs,
            "effective_settings": effective_settings,
            "has_custom_view": c_file.is_file(),
            "warnings": warnings,
        }

    def list_packs(self) -> List[Dict[str, Any]]:
        if not self.apps_dir.is_dir():
            return []
        packs: List[Dict[str, Any]] = []
        for entry in sorted(self.apps_dir.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            if not (entry / "manifest.json").is_file() or not (entry / "recipe.py").is_file():
                continue
            try:
                packs.append(self.get_pack(entry.name))
            except Exception:
                continue
        return packs

    def delete_pack(self, pack_id: str) -> bool:
        pdir = self.pack_dir(pack_id)
        if not pdir.is_dir():
            return False
        shutil.rmtree(pdir)
        return True

    def create_pack_from_recipe(
        self,
        recipe_name: str,
        *,
        pack_id: Optional[str] = None,
        name: Optional[str] = None,
        action_label: Optional[str] = None,
        inputs: Optional[List[Dict[str, Any]]] = None,
        settings: Optional[List[Dict[str, Any]]] = None,
        result_view: Optional[Dict[str, Any]] = None,
    ) -> Path:
        desc = self.recipes.describe_recipe(recipe_name)
        code = self.recipes.load_recipe(recipe_name)
        pid = _safe_pack_id(pack_id or recipe_name)
        param_specs = desc.get("param_specs", {})
        required_set = set(desc.get("required_params", []))

        if inputs is None and settings is None:
            gen_inputs: List[Dict[str, Any]] = []
            gen_settings: List[Dict[str, Any]] = []
            # Parse defaults from recipe AST when available
            default_map: Dict[str, Any] = {}
            try:
                mod_ast = __import__("ast").parse(code)
                for node in mod_ast.body:
                    if isinstance(node, __import__("ast").FunctionDef) and node.name == "run":
                        pos = list(getattr(node.args, "posonlyargs", [])) + list(node.args.args)
                        rest = pos[1:] if pos else []
                        defs = node.args.defaults
                        offset = len(rest) - len(defs)
                        for idx_d, dnode in enumerate(defs):
                            arg_name = rest[offset + idx_d].arg
                            try:
                                default_map[arg_name] = __import__("ast").literal_eval(dnode)
                            except Exception:
                                pass
            except Exception:
                pass

            for p in desc.get("params", []):
                ps = param_specs.get(p, {}) if isinstance(param_specs, Mapping) else {}
                raw_t = str(ps.get("type", "text")).lower()
                if raw_t == "str":
                    raw_t = "text"
                if raw_t not in VALID_FIELD_TYPES:
                    raw_t = "text"
                field_def: Dict[str, Any] = {
                    "name": p,
                    "label": str(ps.get("description") or p),
                    "type": raw_t,
                    "required": p in required_set,
                }
                if p in default_map:
                    field_def["default"] = default_map[p]
                if p in required_set or p not in default_map:
                    gen_inputs.append(field_def)
                else:
                    gen_settings.append(field_def)
            inputs_out = gen_inputs
            settings_out = gen_settings
        else:
            inputs_out = list(inputs or [])
            settings_out = list(settings or [])

        manifest: Dict[str, Any] = {
            "id": pid,
            "name": name or desc.get("description") or pid,
            "version": "1.0.0",
            "author": os.environ.get("USERNAME", ""),
            "description": desc.get("description", ""),
            "screen_codes": desc.get("screen_codes", []),
            "read_only": bool(desc.get("read_only", True)),
            "side_effects": desc.get("side_effects", ""),
            "action_label": action_label or ("조회" if desc.get("read_only", True) else "실행"),
            "inputs": inputs_out,
            "settings": settings_out,
            "result_view": result_view or {"type": "json"},
        }
        return self.save_pack(manifest, code)

    def run_pack(
        self,
        pack_id: str,
        *,
        inputs: Optional[Mapping[str, Any]] = None,
        settings: Optional[Mapping[str, Any]] = None,
        ctl: Any = None,
        raw_values: bool = False,
        on_pid: Optional[Callable[[int], None]] = None,
    ) -> Dict[str, Any]:
        pack = self.get_pack(pack_id)
        manifest = pack["manifest"]
        pdir = Path(pack["path"])
        recipe_path = pdir / "recipe.py"

        bound: Dict[str, Any] = {}
        # 1. Settings defaults + user prefs + runtime overrides
        runtime_settings = dict(settings or {})
        prefs = dict(pack.get("prefs", {}))
        for spec in manifest.get("settings", []):
            fn = spec["name"]
            if fn in runtime_settings:
                val = runtime_settings[fn]
            elif fn in prefs:
                val = prefs[fn]
            else:
                val = spec.get("default")
            if val is not None:
                try:
                    coerced = _coerce_field_value(val, spec)
                except ValueError as exc:
                    raise amis_rpa.ProtocolError(f"설정 '{fn}' 값 오류: {exc}", code="usage", command="app") from exc
                if coerced is not None:
                    bound[fn] = coerced

        # 2. Main inputs
        runtime_inputs = dict(inputs or {})
        for spec in manifest.get("inputs", []):
            fn = spec["name"]
            val = runtime_inputs.get(fn, spec.get("default"))
            if _is_missing_required(val) and spec.get("required"):
                raise amis_rpa.ProtocolError(
                    f"필수 입력 '{spec.get('label') or fn}'이(가) 비어 있습니다.",
                    code="usage",
                    command="app",
                )
            if val is not None and not (isinstance(val, str) and not val.strip() and spec.get("type") != "text"):
                try:
                    coerced = _coerce_field_value(val, spec)
                except ValueError as exc:
                    raise amis_rpa.ProtocolError(f"입력 '{spec.get('label') or fn}' 값 오류: {exc}", code="usage", command="app") from exc
                if coerced is not None:
                    bound[fn] = coerced

        mod_name = f"_amis_pack_{re.sub(r'[^A-Za-z0-9_]', '_', manifest['id'])}"
        spec = importlib.util.spec_from_file_location(mod_name, str(recipe_path))
        if spec is None or spec.loader is None:
            raise amis_rpa.ProtocolError(f"Failed to load pack recipe: {recipe_path}", code="internal", command="app")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)  # type: ignore[union-attr]

        run_fn = getattr(mod, "run", None)
        if not callable(run_fn):
            raise amis_rpa.ProtocolError(f"Pack '{pack_id}' does not define callable `run`", code="usage", command="app")

        sig_run = inspect.signature(run_fn)
        accepts_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_run.parameters.values())
        run_kwargs = dict(bound) if accepts_kw else {k: v for k, v in bound.items() if k in sig_run.parameters}

        t0 = time.monotonic()
        pc_out: Any = None
        verified: Optional[bool] = None
        with amis_rpa.AmisSession(ctl, raw_values=raw_values, use_bridge=False) as amis:
            if on_pid is not None and amis._proc is not None and amis._proc.pid:
                on_pid(int(amis._proc.pid))
            result = run_fn(amis, **run_kwargs)
            pc_fn = getattr(mod, "post_check", None)
            if callable(pc_fn):
                pc_sig = inspect.signature(pc_fn)
                pc_kw_any = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in pc_sig.parameters.values())
                pc_kwargs = dict(bound) if pc_kw_any else {k: v for k, v in bound.items() if k in pc_sig.parameters}
                pc_out = pc_fn(amis, result, **pc_kwargs)
                if isinstance(pc_out, Mapping):
                    verified = bool(pc_out.get("ok", True))
                else:
                    verified = bool(pc_out)

        elapsed_ms = int((time.monotonic() - t0) * 1000)
        return {
            "ok": (verified is not False),
            "pack_id": manifest["id"],
            "name": manifest["name"],
            "read_only": manifest["read_only"],
            "result": result,
            "post_check": pc_out,
            "verified": verified,
            "duration_ms": elapsed_ms,
        }

    # ---- Export / Import (.amispack.zip) ----

    def export_packs(
        self,
        pack_ids: Sequence[str],
        out_path: Union[str, os.PathLike, None] = None,
    ) -> Union[Path, bytes]:
        if not pack_ids:
            raise amis_rpa.ProtocolError("내보낼 기능 팩 ID를 1개 이상 선택하세요.", code="usage", command="app")

        bundle_meta: Dict[str, Any] = {
            "format": BUNDLE_FORMAT,
            "version": BUNDLE_VERSION,
            "exported_at": _now_iso(),
            "packs": [],
        }
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for raw_id in pack_ids:
                pack = self.get_pack(raw_id)
                pid = pack["id"]
                pdir = Path(pack["path"])
                manifest = pack["manifest"]
                bundle_meta["packs"].append({
                    "id": pid,
                    "name": manifest["name"],
                    "version": manifest["version"],
                    "read_only": manifest["read_only"],
                })
                zf.writestr(f"packs/{pid}/manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
                zf.writestr(f"packs/{pid}/recipe.py", (pdir / "recipe.py").read_text(encoding="utf-8"))
                loc_data = self._collect_locators_for_manifest(manifest, existing_dir=pdir)
                if loc_data:
                    zf.writestr(f"packs/{pid}/locators.json", json.dumps(loc_data, ensure_ascii=False, indent=2) + "\n")
                c_file = pdir / "custom_view.html"
                if c_file.is_file():
                    zf.writestr(f"packs/{pid}/custom_view.html", c_file.read_text(encoding="utf-8"))
            zf.writestr("bundle.json", json.dumps(bundle_meta, ensure_ascii=False, indent=2) + "\n")

        raw_bytes = buf.getvalue()
        if out_path is not None:
            dest = Path(out_path)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(raw_bytes)
            return dest
        return raw_bytes

    @staticmethod
    def _validate_zip_members(zf: zipfile.ZipFile) -> None:
        infos = zf.infolist()
        if len(infos) > MAX_BUNDLE_ENTRIES:
            raise amis_rpa.ProtocolError("Bundle contains too many entries", code="usage", command="app")
        total_size = 0
        for info in infos:
            name = info.filename.replace("\\", "/")
            if not name or name.startswith("/") or ":" in name or ".." in name.split("/"):
                raise amis_rpa.ProtocolError(f"Unsafe zip entry path rejected: {info.filename!r}", code="usage", command="app")
            total_size += int(info.file_size)
            if total_size > MAX_BUNDLE_UNCOMPRESSED_BYTES:
                raise amis_rpa.ProtocolError("Bundle uncompressed size exceeds 20 MB limit", code="usage", command="app")

    def inspect_bundle_bytes(self, zip_bytes: bytes) -> Dict[str, Any]:
        try:
            zf_ctx = zipfile.ZipFile(io.BytesIO(zip_bytes), "r")
        except zipfile.BadZipFile as exc:
            raise amis_rpa.ProtocolError(f"올바른 .amispack.zip 파일이 아닙니다: {exc}", code="usage", command="app") from exc

        with zf_ctx as zf:
            self._validate_zip_members(zf)
            files_by_pack: Dict[str, Dict[str, str]] = {}
            for info in zf.infolist():
                if info.is_dir():
                    continue
                norm = info.filename.replace("\\", "/")
                parts = norm.split("/")
                if len(parts) == 3 and parts[0] == "packs" and parts[2] in (
                    "manifest.json", "recipe.py", "locators.json", "custom_view.html"
                ):
                    pid = parts[1]
                    files_by_pack.setdefault(pid, {})[parts[2]] = zf.read(info).decode("utf-8")

            if not files_by_pack:
                raise amis_rpa.ProtocolError("번들 안에 유효한 packs/<id>/... 항목이 없습니다.", code="usage", command="app")

            previews: List[Dict[str, Any]] = []
            errors: List[str] = []
            for dir_pid, content_map in sorted(files_by_pack.items()):
                if "manifest.json" not in content_map or "recipe.py" not in content_map:
                    errors.append(f"{dir_pid}: manifest.json 또는 recipe.py 누락")
                    continue
                try:
                    m_raw = json.loads(content_map["manifest.json"])
                    custom_html = content_map.get("custom_view.html")
                    val = self.validate_pack_contents(m_raw, content_map["recipe.py"], custom_view_html=custom_html)
                    manifest = val["manifest"]
                    if manifest["id"] != dir_pid:
                        raise amis_rpa.ProtocolError(
                            f"Pack folder {dir_pid!r} mismatches manifest.id {manifest['id']!r}",
                            code="usage",
                            command="app",
                        )
                    conflict_info: Optional[Dict[str, Any]] = None
                    if self.pack_dir(manifest["id"]).is_dir():
                        try:
                            cur = self.get_pack(manifest["id"])["manifest"]
                            conflict_info = {"installed_version": cur.get("version", ""), "incoming_version": manifest["version"]}
                        except Exception:
                            conflict_info = {"installed_version": "unknown", "incoming_version": manifest["version"]}
                    locs = json.loads(content_map["locators.json"]) if "locators.json" in content_map else {}
                    previews.append({
                        "id": manifest["id"],
                        "name": manifest["name"],
                        "version": manifest["version"],
                        "author": manifest["author"],
                        "description": manifest["description"],
                        "read_only": manifest["read_only"],
                        "side_effects": manifest["side_effects"],
                        "screen_codes": manifest["screen_codes"],
                        "has_post_check": val["code_report"]["has_post_check"],
                        "warnings": val["warnings"],
                        "conflict": conflict_info,
                        "locator_count": sum(len(v) for v in locs.values() if isinstance(v, Mapping)),
                        "_manifest": manifest,
                        "_recipe_code": content_map["recipe.py"],
                        "_locators": locs,
                        "_custom_view": custom_html,
                    })
                except Exception as exc:
                    errors.append(f"{dir_pid}: {exc}")

            public_packs = [
                {k: v for k, v in p.items() if not k.startswith("_")}
                for p in previews
            ]
            return {
                "ok": len(errors) == 0 and len(previews) > 0,
                "pack_count": len(previews),
                "packs": public_packs,
                "errors": errors,
                "_internal_packs": previews,
            }

    def inspect_bundle(self, zip_path: Union[str, os.PathLike]) -> Dict[str, Any]:
        p = Path(zip_path)
        if not p.is_file():
            raise FileNotFoundError(f"Bundle not found: {p}")
        rep = self.inspect_bundle_bytes(p.read_bytes())
        rep.pop("_internal_packs", None)
        return rep

    def _next_copy_id(self, base_id: str) -> str:
        idx = 2
        while True:
            cand = f"{base_id}_{idx}"
            if not self.pack_dir(cand).exists():
                return cand
            idx += 1

    def import_bundle_bytes(
        self,
        zip_bytes: bytes,
        *,
        approve: bool = False,
        conflict: str = "overwrite",
    ) -> Dict[str, Any]:
        conflict_mode = conflict.strip().lower()
        if conflict_mode not in ("overwrite", "copy", "skip"):
            raise amis_rpa.ProtocolError(f"Unsupported conflict policy: {conflict!r}", code="usage", command="app")

        inspected = self.inspect_bundle_bytes(zip_bytes)
        if not inspected["ok"]:
            raise amis_rpa.ProtocolError(
                "번들 검증 실패: " + "; ".join(inspected["errors"]),
                code="usage",
                command="app",
            )

        internal = inspected.pop("_internal_packs")
        if not approve:
            raise amis_rpa.ApprovalRequiredError(
                f"{inspected['pack_count']}개의 기능 팩(Python 코드 포함)을 설치하려면 사용자 승인(--approve)이 필요합니다.",
                code="approval_required",
                command="app",
                recipe_info={"action": "app_import", "packs": inspected["packs"]},
            )

        installed: List[Dict[str, Any]] = []
        skipped: List[str] = []
        for item in internal:
            orig_id = item["id"]
            exists = self.pack_dir(orig_id).exists()
            if exists and conflict_mode == "skip":
                skipped.append(orig_id)
                continue
            target_id = self._next_copy_id(orig_id) if (exists and conflict_mode == "copy") else orig_id
            manifest = dict(item["_manifest"])
            manifest["id"] = target_id
            self.save_pack(
                manifest,
                item["_recipe_code"],
                locators=item["_locators"],
                custom_view=item["_custom_view"],
            )
            # Also register bundled locators into RecipeStore for cross-tool visibility
            for sc, entries in (item["_locators"] or {}).items():
                if not isinstance(entries, Mapping):
                    continue
                for loc_name, loc_entry in entries.items():
                    if isinstance(loc_entry, Mapping) and isinstance(loc_entry.get("selector"), Mapping):
                        self.recipes.save_locator(
                            str(sc),
                            str(loc_name),
                            loc_entry["selector"],
                            note=str(loc_entry.get("note", f"imported:{target_id}")),
                        )
            installed.append({"id": target_id, "source_id": orig_id, "name": manifest["name"]})

        return {
            "ok": True,
            "installed": installed,
            "skipped": skipped,
        }

    def import_bundle(
        self,
        zip_path: Union[str, os.PathLike],
        *,
        approve: bool = False,
        conflict: str = "overwrite",
    ) -> Dict[str, Any]:
        p = Path(zip_path)
        if not p.is_file():
            raise FileNotFoundError(f"Bundle not found: {p}")
        return self.import_bundle_bytes(p.read_bytes(), approve=approve, conflict=conflict)


def sync_app_host_runtime(
    local_dir: Union[str, os.PathLike, None] = None,
    *,
    source_scripts_dir: Union[str, os.PathLike, None] = None,
) -> Path:
    """Copy self-contained App Host scripts, Web UI assets, and amis_ctl.exe into ~/.amis_rpa/local/app_host/."""
    store = AppPackStore(local_dir)
    store.ensure_dirs()
    dest = store.app_host_dir
    src = Path(source_scripts_dir) if source_scripts_dir is not None else Path(__file__).resolve().parent

    for fname in ("amis_app.py", "amis_app_pack.py", "amis_rpa.py", "amis_bridge.py", "amis_cli.py"):
        sf = src / fname
        if sf.is_file():
            shutil.copy2(sf, dest / fname)

    for folder in ("app_ui", "ui"):
        sdir = src / folder
        if sdir.is_dir():
            tdir = dest / folder
            tdir.mkdir(parents=True, exist_ok=True)
            for item in sdir.iterdir():
                if item.is_file():
                    shutil.copy2(item, tdir / item.name)

    src_bin = src / "bin" / "amis_ctl.exe"
    if src_bin.is_file():
        tbin = dest / "bin"
        tbin.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_bin, tbin / "amis_ctl.exe")

    return dest


def _set_lnk_run_as_admin(lnk_path: Path) -> None:
    """Set SLDF_RUNAS_USER (0x20) bit in ShellLinkHeader flags at offset 0x14 (byte 0x15 |= 0x20)."""
    data = bytearray(lnk_path.read_bytes())
    if len(data) < 0x4C or data[:4] != b"L\x00\x00\x00":
        raise RuntimeError(f"Invalid Windows .lnk header: {lnk_path}")
    data[0x15] |= 0x20
    lnk_path.write_bytes(bytes(data))


def _console_encoding() -> str:
    """Encoding of Windows PowerShell 5.1 piped output (OEM code page, e.g. cp949)."""
    if os.name == "nt":
        import ctypes

        return f"cp{ctypes.windll.kernel32.GetOEMCP()}"
    return "utf-8"


def _resolve_desktop_dir() -> Path:
    if os.name == "nt":
        # Ask the shell directly (Unicode API) instead of parsing PowerShell output, which is
        # emitted in the console code page (cp949) and breaks on Korean/OneDrive desktop paths.
        import ctypes
        from ctypes import wintypes

        CSIDL_DESKTOPDIRECTORY = 0x0010
        buf = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, CSIDL_DESKTOPDIRECTORY, None, 0, buf) == 0 and buf.value:
            return Path(buf.value)
    return Path.home() / "Desktop"


def install_desktop_shortcut(
    local_dir: Union[str, os.PathLike, None] = None,
    *,
    shortcut_name: str = "AMIS Apps",
    run_as_admin: bool = True,
    desktop_dir: Union[str, os.PathLike, None] = None,
    source_scripts_dir: Union[str, os.PathLike, None] = None,
) -> Dict[str, Any]:
    """Sync self-contained app_host runtime and create a Windows Desktop `.lnk` shortcut."""
    app_host = sync_app_host_runtime(local_dir, source_scripts_dir=source_scripts_dir)
    entry_py = app_host / "amis_app.py"

    exe = Path(sys.executable)
    pythonw = exe.with_name("pythonw.exe")
    target_exe = str(pythonw if pythonw.is_file() else exe)

    dest_dir = Path(desktop_dir) if desktop_dir is not None else _resolve_desktop_dir()
    dest_dir.mkdir(parents=True, exist_ok=True)
    safe_label = re.sub(r'[<>:"/\\|?*]', "_", shortcut_name).strip() or "AMIS Apps"
    lnk_path = dest_dir / f"{safe_label}.lnk"

    if os.name != "nt":
        raise amis_rpa.ProtocolError("Desktop .lnk shortcut creation is Windows-only", code="usage", command="app")

    def _ps_q(val: str) -> str:
        return "'" + val.replace("'", "''") + "'"

    ps_script = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$sc = $ws.CreateShortcut({_ps_q(str(lnk_path))}); "
        f"$sc.TargetPath = {_ps_q(target_exe)}; "
        f"$sc.Arguments = {_ps_q(chr(34) + str(entry_py) + chr(34))}; "
        f"$sc.WorkingDirectory = {_ps_q(str(app_host))}; "
        "$sc.Description = 'AMIS Apps Launcher'; "
        "$sc.Save()"
    )
    import base64
    encoded_ps = base64.b64encode(ps_script.encode("utf-16-le")).decode("ascii")
    proc = subprocess.run(
        ["powershell", "-NoProfile", "-EncodedCommand", encoded_ps],
        capture_output=True,
        text=True,
        encoding=_console_encoding(),
        errors="replace",
        timeout=15,
    )
    if proc.returncode != 0 or not lnk_path.is_file():
        raise amis_rpa.ProtocolError(
            f"바로가기 생성 실패: {proc.stderr.strip() or proc.stdout.strip()}",
            code="internal",
            command="app",
        )
    if run_as_admin:
        _set_lnk_run_as_admin(lnk_path)

    return {
        "ok": True,
        "shortcut_path": str(lnk_path),
        "app_host": str(app_host),
        "target_exe": target_exe,
        "entry_script": str(entry_py),
        "run_as_admin": bool(run_as_admin),
    }
