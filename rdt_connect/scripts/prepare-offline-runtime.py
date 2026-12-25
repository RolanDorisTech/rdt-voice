#!/usr/bin/env python3
"""Install pinned local browser-runtime assets into a prepared RDT Voice web bundle."""
import argparse
import base64
import hashlib
import html
import os
import json
import pathlib
import re
import shutil
import subprocess
import sys

FALLBACK = "https://cdn.jsdelivr.net/npm/@huggingface/transformers@${s.env.version}/dist/"
LOCAL_FALLBACK = '${new URL("./",import.meta.url).href}'
COMPAT_NAME = "rdt-easywhisper-compat-sequential-r71.min.js"

WORKER_REPLACEMENTS = [
    (
        'const TF_DIST = "https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.7.1/dist/";',
        'const TF_DIST = new URL("./assets/rdt-offline-runtime/modern/", import.meta.url).href;',
    ),
    (
        'const ORT_WASM_DIST = "https://cdn.jsdelivr.net/npm/onnxruntime-web@1.22.0-dev.20250409-89f8206ba4/dist/";',
        'const ORT_WASM_DIST = new URL("./assets/rdt-offline-runtime/modern/", import.meta.url).href;',
    ),
    (
        'new URL("./rdt-easywhisper-compat-sequential-r71.min.js", import.meta.url).href',
        'new URL("./assets/rdt-offline-runtime/modern/rdt-easywhisper-compat-sequential-r71.min.js", import.meta.url).href',
    ),
    (
        '"https://cdn.jsdelivr.net/npm/onnxruntime-web@1.17.3/dist/esm/ort.wasm.min.js"',
        'new URL("./assets/rdt-offline-runtime/legacy/ort.wasm.min.js", import.meta.url).href',
    ),
    (
        '"https://cdn.jsdelivr.net/npm/onnxruntime-web@1.17.3/dist/ort-wasm.wasm"',
        'new URL("./assets/rdt-offline-runtime/legacy/ort-wasm.wasm", import.meta.url).href',
    ),
]

WORKER_STATIC_IMPORT = (
    'import { pipeline, env } from '
    '"https://cdn.jsdelivr.net/npm/@huggingface/transformers@3.7.1/dist/transformers.min.js";'
)
WORKER_STATIC_IMPORT_LOCAL = (
    'import { pipeline, env } from "./assets/rdt-offline-runtime/modern/transformers.min.js";'
)
WORKER_DYNAMIC_IMPORT = (
    'const { pipeline, env } = await import(TF_DIST + "transformers.min.js");'
)
WORKER_LOCAL_TF_DIST = (
    'const TF_DIST = new URL("./assets/rdt-offline-runtime/modern/", import.meta.url).href;'
)


def patch_worker_source(worker):
    """Patch legacy worker assets and accept the exact already-local V70 form.

    All source alternatives are explicit and fail closed. In particular,
    an already-local Transformers/ONNX runtime does not skip the required
    compatibility-worker relocation.
    """
    import re

    local_patterns = (
        # V70 resolves the local runtime root once, then resolves both modern
        # runtime distributions relative to that exact root.
        re.compile(
            r'\bconst\s+RDT_OFFLINE_RUNTIME_ROOT\s*=\s*new\s+URL\('
            r'\s*["\']\./assets/rdt-offline-runtime/["\']\s*,'
            r'\s*import\.meta\.url\s*\)\s*;'
        ),
        re.compile(
            r'\bconst\s+TF_DIST\s*=\s*new\s+URL\('
            r'\s*["\']modern/["\']\s*,'
            r'\s*RDT_OFFLINE_RUNTIME_ROOT\s*\)\.href\s*;'
        ),
        re.compile(
            r'\bconst\s+ORT_WASM_DIST\s*=\s*new\s+URL\('
            r'\s*["\']modern/["\']\s*,'
            r'\s*RDT_OFFLINE_RUNTIME_ROOT\s*\)\.href\s*;'
        ),
        re.compile(
            r'\bconst\s+RDT_COMPAT_ORT_WASM_MODULE_URL\s*=\s*new\s+URL\('
            r'\s*["\']legacy/ort\.wasm\.min\.js["\']\s*,'
            r'\s*RDT_OFFLINE_RUNTIME_ROOT\s*\)\.href\s*;'
        ),
        re.compile(
            r'\bconst\s+RDT_COMPAT_ORT_WASM_BINARY\s*=\s*new\s+URL\('
            r'\s*["\']legacy/ort-wasm\.wasm["\']\s*,'
            r'\s*RDT_OFFLINE_RUNTIME_ROOT\s*\)\.href\s*;'
        ),
    )

    if not isinstance(worker, str):
        fail("worker source must be text")

    # These entries correspond positionally to WORKER_REPLACEMENTS.
    # For V70 only the first, second, fourth and fifth entries may already be
    # expressed via RDT_OFFLINE_RUNTIME_ROOT. The compatibility worker path
    # must still be relocated to the packaged runtime directory.
    for index, (old, new) in enumerate(WORKER_REPLACEMENTS):
        old_count = worker.count(old)

        if old_count == 1:
            worker = worker.replace(old, new, 1)
            continue

        if old_count > 1:
            fail(f"worker patch anchor {index} is ambiguous: {old_count} matches")

        # V70's exact modern runtime-root equivalents.
        if index in (0, 1, 3, 4):
            pattern = local_patterns[index]
            matches = list(pattern.finditer(worker))
            if len(matches) == 1:
                continue
            fail(
                f"worker patch anchor {index}: legacy matches=0, "
                f"verified V70 local matches={len(matches)}"
            )

        # The compatibility import is intentionally *not* accepted as an
        # unmodified path. It must live inside assets/rdt-offline-runtime/modern.
        if index == 2:
            already_local = (
                worker.count(new) == 1
                and "assets/rdt-offline-runtime/modern/rdt-easywhisper-compat-sequential-r71.min.js"
                    in new
            )
            if already_local:
                continue
            fail(
                "worker compatibility asset is neither the exact legacy path "
                "nor the verified Connect-local runtime path"
            )

        fail(f"worker patch anchor {index} has an unrecognized source form")

    static_count = worker.count(WORKER_STATIC_IMPORT)
    dynamic_count = worker.count(WORKER_DYNAMIC_IMPORT)
    local_tf_dist_count = worker.count(WORKER_LOCAL_TF_DIST)
    v70_tf_dist_count = len(list(local_patterns[1].finditer(worker)))

    # V70 declares the bindings before entering its guarded dynamic import:
    #   let pipeline, env;
    #   ({ pipeline, env } = await import(TF_DIST + "transformers.min.js"));
    # Keep this distinct from both the legacy static import and the older
    # dynamic declaration form. Require each V70 construct exactly once.
    v70_assignment_import_pattern = re.compile(
        r'\(\s*\{\s*pipeline\s*,\s*env\s*\}\s*=\s*await\s+import\('
        r'\s*TF_DIST\s*\+\s*["\']transformers\.min\.js["\']\s*'
        r'\)\s*\)\s*;'
    )
    v70_assignment_import_count = len(
        list(v70_assignment_import_pattern.finditer(worker))
    )
    v70_binding_declaration_count = len(
        re.findall(r'\blet\s+pipeline\s*,\s*env\s*;', worker)
    )

    if static_count == 1 and dynamic_count == 0:
        worker = worker.replace(
            WORKER_STATIC_IMPORT,
            WORKER_STATIC_IMPORT_LOCAL,
            1,
        )
    elif (
        static_count == 0
        and dynamic_count == 1
        and (local_tf_dist_count == 1 or v70_tf_dist_count == 1)
    ):
        # Previously supported Connect dynamic import form.
        pass
    elif (
        static_count == 0
        and dynamic_count == 0
        and local_tf_dist_count == 0
        and v70_tf_dist_count == 1
        and v70_assignment_import_count == 1
        and v70_binding_declaration_count == 1
    ):
        # Exact V70 assignment import form. Its local module URL has already
        # been verified above; leave the import expression unchanged.
        pass
    else:
        fail(
            "worker Transformers import form is not uniquely supported "
            f"(static={static_count}, dynamic={dynamic_count}, "
            f"legacy_local_tf_dist={local_tf_dist_count}, "
            f"v70_local_tf_dist={v70_tf_dist_count}, "
            f"v70_assignment_import={v70_assignment_import_count}, "
            f"v70_binding_declaration={v70_binding_declaration_count})"
        )

    # Validate resolved local asset declarations, not one particular spelling
    # of their relative URL. V70 intentionally resolves legacy assets from:
    #   RDT_OFFLINE_RUNTIME_ROOT = new URL("./assets/rdt-offline-runtime/", import.meta.url)
    #   new URL("legacy/ort.wasm.min.js", RDT_OFFLINE_RUNTIME_ROOT)
    # The resulting URL is the same packaged asset as an explicit
    # "./assets/rdt-offline-runtime/legacy/..." URL.
    compatibility_worker_reference = WORKER_REPLACEMENTS[2][1]
    if worker.count(compatibility_worker_reference) != 1:
        fail(
            "worker compatibility module must resolve exactly once to the "
            "Connect-local modern runtime asset"
        )

    if "transformers.min.js" not in worker:
        fail("worker is missing the pinned local Transformers.js module reference")

    legacy_module_reference_count = (
        worker.count(WORKER_REPLACEMENTS[3][1])
        + len(list(local_patterns[3].finditer(worker)))
    )
    legacy_binary_reference_count = (
        worker.count(WORKER_REPLACEMENTS[4][1])
        + len(list(local_patterns[4].finditer(worker)))
    )
    if legacy_module_reference_count != 1:
        fail(
            "worker legacy ONNX module must resolve exactly once through a "
            "pinned local runtime URL "
            f"(found {legacy_module_reference_count})"
        )
    if legacy_binary_reference_count != 1:
        fail(
            "worker legacy ONNX binary must resolve exactly once through a "
            "pinned local runtime URL "
            f"(found {legacy_binary_reference_count})"
        )

    if "https://cdn.jsdelivr.net/npm/@huggingface/transformers@" in worker:
        fail("worker retains a Transformers.js CDN dependency")
    if "https://cdn.jsdelivr.net/npm/onnxruntime-web@" in worker:
        fail("worker retains an ONNX Runtime CDN dependency")

    final_tf_count = (
        len(list(local_patterns[1].finditer(worker)))
        + worker.count(WORKER_LOCAL_TF_DIST)
    )
    final_ort_count = (
        len(list(local_patterns[2].finditer(worker)))
        + worker.count(WORKER_REPLACEMENTS[1][1])
    )
    if final_tf_count != 1 or final_ort_count != 1:
        fail(
            "worker local Transformers/ONNX runtime declarations are not unique "
            f"(TF={final_tf_count}, ORT={final_ort_count})"
        )

    return worker


def fail(message):
    raise SystemExit("STOP: " + message)

def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def patch_fallback(text, label):
    wrapped = f"[{FALLBACK}]({FALLBACK})"
    if text.count(wrapped) == 1:
        text = text.replace(wrapped, LOCAL_FALLBACK, 1)
    elif text.count(FALLBACK) == 1:
        text = text.replace(FALLBACK, LOCAL_FALLBACK, 1)
    else:
        fail(f"{label}: expected one CDN fallback, found {text.count(FALLBACK)}")
    if "cdn.jsdelivr.net" in text:
        fail(f"{label}: CDN reference remains after fallback patch")
    return text

def syntax_check(path, node):
    result = subprocess.run(
        [node, "--input-type=module", "--check"],
        input=path.read_text(encoding="utf-8"),
        text=True,
        encoding="utf-8",
        capture_output=True,
        timeout=60,
    )
    if result.returncode:
        fail(f"JavaScript syntax check failed for {path.name}: {result.stderr.strip()}")


def refresh_inline_script_csp(document):
    """Add CSP SHA-256 sources for every final inline script block."""
    meta_re = re.compile(
        r"<meta\b(?=[^>]*\bhttp-equiv\s*=\s*['\"]Content-Security-Policy['\"])[^>]*>",
        re.I,
    )
    metas = list(meta_re.finditer(document))
    if len(metas) != 1:
        fail(f"expected exactly one CSP meta tag, found {len(metas)}")

    scripts = re.findall(r"<script\b([^>]*)>(.*?)</script\s*>", document, re.I | re.S)
    hashes = set()
    for attrs, body in scripts:
        if re.search(r"\bsrc\s*=", attrs, re.I):
            continue
        typ = re.search(r"\btype\s*=\s*['\"]([^'\"]+)['\"]", attrs, re.I)
        if typ and typ.group(1).lower() in (
            "application/json", "application/ld+json", "text/template"
        ):
            continue
        digest = base64.b64encode(hashlib.sha256(body.encode("utf-8")).digest()).decode("ascii")
        hashes.add("'sha256-" + digest + "'")

    tag = metas[0].group(0)
    content = re.search(r"\bcontent\s*=\s*(['\"])(.*?)\1", tag, re.I | re.S)
    if not content:
        fail("CSP meta tag has no quoted content attribute")
    quote, policy = content.group(1), html.unescape(content.group(2))
    directives = [part.strip() for part in policy.split(";") if part.strip()]
    script_elem = next((i for i, d in enumerate(directives)
                        if d.split()[0].lower() == "script-src-elem"), None)
    script_src = next((i for i, d in enumerate(directives)
                       if d.split()[0].lower() == "script-src"), None)
    index = script_elem if script_elem is not None else script_src
    if index is None:
        directives.append("script-src 'self'")
        index = len(directives) - 1

    parts = directives[index].split()
    for digest in sorted(hashes):
        if digest not in parts:
            parts.append(digest)
    directives[index] = " ".join(parts)
    updated = "; ".join(directives)

    replacement = "content=" + quote + html.escape(
        updated, quote=(quote == '"')
    ) + quote
    tag2 = tag[:content.start()] + replacement + tag[content.end():]
    document = document[:metas[0].start()] + tag2 + document[metas[0].end():]

    # Verify each inline script against the effective element directive.
    effective = next((d.split()[1:] for d in directives
                      if d.split()[0].lower() == "script-src-elem"),
                     next((d.split()[1:] for d in directives
                           if d.split()[0].lower() == "script-src"), []))
    missing = hashes.difference(effective)
    if missing:
        fail(f"CSP inline script hashes remain missing: {len(missing)}")
    return document


REMOTE_ORIGIN_TRANSFORM = "rdt-connect-offline-easywhisper-remote-origin-v3"
REMOTE_ORIGIN_MARKER = "/* RDT_CONNECT_REMOTE_ORIGIN_V1 */"
NATIVE_OOM_TRANSFORM = "rdt-connect-offline-easywhisper-v3-native-oom-bridge-v1"

def patch_connect_remote_backend_origin(index_html):
    def replace_once(document, old, new, label):
        count = document.count(old)
        if count != 1:
            fail(f'{label}: expected one source match, found {count}')
        return document.replace(old, new, 1)
    """Give paired remote HTTPS pages a same-origin API default; preserve local defaults."""
    if REMOTE_ORIGIN_MARKER in index_html:
        fail("Connect remote-origin transformation is already present")
    old_helper = re.compile(
        r"function rdtDefaultLocalBackendUrl\(port = FALLBACK_PORT\)\s*\{.*?"
        r"const RDT_DEFAULT_BACKEND_URL = rdtDefaultLocalBackendUrl\(FALLBACK_PORT\);[^\n]*\n"
        r"\s*const RDT_LOOPBACK_HOSTS = \[\"127\.0\.0\.1\",\"localhost\"\];[^\n]*",
        re.S,
    )
    new_helper = """/* RDT_CONNECT_REMOTE_ORIGIN_V1 */
const RDT_LOOPBACK_HOSTS = ["127.0.0.1","localhost","::1"];
function rdtDefaultLocalBackendUrl(port = FALLBACK_PORT){
  const scheme = (typeof window !== "undefined" && window.location.protocol === "https:") ? "https" : "http";
  return `${scheme}://127.0.0.1:${String(port || FALLBACK_PORT)}`;
}
function rdtIsRemoteBackendPage(){
  if(typeof window === "undefined" || !window.location) return false;
  const loc = window.location;
  if(loc.protocol !== "https:" || RDT_LOOPBACK_HOSTS.includes(loc.hostname)) return false;
  return !(loc.hostname.toLowerCase() === "rolandoristech.github.io" &&
    String(loc.pathname || "").startsWith("/rdt-voice/"));
}
function rdtDefaultBackendUrl(port = FALLBACK_PORT){
  return rdtIsRemoteBackendPage() ? window.location.origin : rdtDefaultLocalBackendUrl(port);
}
const RDT_DEFAULT_BACKEND_URL = rdtDefaultBackendUrl(FALLBACK_PORT);"""
    index_html, count = old_helper.subn(new_helper, index_html, count=1)
    if count != 1:
        fail("remote-origin transformation could not identify the original default URL helper")

    index_html = replace_once(
        index_html,
        "const h = u.hostname;",
        "const h = u.hostname;\n"
        "    if(rdtIsRemoteBackendPage() && u.origin === window.location.origin) return true;",
        "same-origin backend URL allow rule",
    )
    index_html = replace_once(
        index_html,
        "const [backends,setBackends]=useState([{id:\"default\",url:RDT_DEFAULT_BACKEND_URL,name:\"Local 8888\",selected:true}]);",
        "const [backends,setBackends]=useState([{id:\"default\",url:RDT_DEFAULT_BACKEND_URL,name:rdtIsRemoteBackendPage() ? \"RDT Voice\" : \"Local 8888\",selected:true}]);",
        "initial default backend row",
    )
    index_html = replace_once(
        index_html,
        "const defaultBaseUrl = useMemo(()=>rdtDefaultLocalBackendUrl(port), [port]);",
        "const defaultBaseUrl = useMemo(()=>rdtDefaultBackendUrl(port), [port]);",
        "settings default backend URL",
    )

    lines = index_html.splitlines(keepends=True)
    starts = [
        i for i, line in enumerate(lines)
        if line.strip() == "const preferred = new URL(rdtDefaultLocalBackendUrl(savedPort));"
    ]
    if len(starts) != 1:
        fail(f"saved default backend migration anchor count was {len(starts)}")
    start = starts[0]
    ends = [
        i for i in range(start + 1, min(len(lines), start + 8))
        if "return {...p,url:u.toString().replace(/\\/$/,\"\"),name:`Local ${savedPort}`};" in lines[i]
    ]
    if len(ends) != 1:
        fail("saved default backend migration return was not found exactly once")
    end = ends[0]
    indent = lines[start][:len(lines[start]) - len(lines[start].lstrip())]
    lines[start:end + 1] = [
        indent + "const preferred = new URL(rdtDefaultBackendUrl(savedPort));\n",
        indent + "return {...p,url:preferred.origin,name:rdtIsRemoteBackendPage() ? \"RDT Voice\" : `Local ${savedPort}`};\n",
    ]
    index_html = "".join(lines)

    index_html = replace_once(
        index_html,
        "catch(e){return {...p,url:rdtDefaultLocalBackendUrl(savedPort),name:`Local ${savedPort}`}}",
        "catch(e){return {...p,url:rdtDefaultBackendUrl(savedPort),name:rdtIsRemoteBackendPage() ? \"RDT Voice\" : `Local ${savedPort}`}}",
        "malformed saved-default fallback",
    )
    index_html = replace_once(
        index_html,
        'const migrated = migratedRaw.length ? migratedRaw : [{id:"default",url:rdtDefaultLocalBackendUrl(savedPort),name:`Local ${savedPort}`,selected:true}];',
        'const migrated = migratedRaw.length ? migratedRaw : [{id:"default",url:rdtDefaultBackendUrl(savedPort),name:rdtIsRemoteBackendPage() ? "RDT Voice" : `Local ${savedPort}`,selected:true}];',
        "empty saved-default fallback",
    )

    lines = index_html.splitlines(keepends=True)
    effects = [
        i for i, line in enumerate(lines)
        if 'useEffect(()=>{ setBackends(prev=>prev.map(b=>{ if(b.id==="default"){' in line
        and '},[port]);' in line
    ]
    if len(effects) != 1:
        fail(f"default-backend port-change effect count was {len(effects)}")
    i = effects[0]
    indent = lines[i][:len(lines[i]) - len(lines[i].lstrip())]
    lines[i:i + 1] = [
        indent + 'useEffect(()=>{ setBackends(prev=>prev.map(b=>{\n',
        indent + '  if(b.id==="default"){\n',
        indent + '    try{const u=new URL(b.url); if(!RDT_LOOPBACK_HOSTS.includes(u.hostname)) return b;}catch(e){}\n',
        indent + '    return {...b,url:rdtDefaultBackendUrl(port),name:rdtIsRemoteBackendPage() ? "RDT Voice" : `Local ${port}`};\n',
        indent + '  }\n',
        indent + '  return b;\n',
        indent + '})); },[port]);\n',
    ]
    index_html = "".join(lines)

    if index_html.count(REMOTE_ORIGIN_MARKER) != 1:
        fail("remote-origin transformation marker count is not one")
    return index_html



def apply_connect_native_oom_bridge(document):
    "Add Connect-localized native-server OOM handling to verified R99 HTML."
    forbidden = (
        "RDT_CONNECT_NATIVE_OOM_MESSAGE",
        "rdt_connect_native_oom_message",
        "rdtIsNativeServerOutOfMemory",
        "RDT_NATIVE_SERVER_OUT_OF_MEMORY",
    )
    present = [marker for marker in forbidden if marker in document]
    if present:
        fail("R99 source already contains OOM bridge markers: " + ", ".join(present))

    def replace_once(old, *parts):
        nonlocal document
        if len(parts) < 2:
            fail("native OOM bridge replacement is missing content or label")
        label = parts[-1]
        new = "".join(parts[:-1])
        count = document.count(old)
        if count != 1:
            fail(f"native OOM bridge {label}: expected one anchor, found {count}")
        document = document.replace(old, new, 1)

    replace_once(
        "let RDT_LANG = rdtDetectDisplayLanguage();",
        "let RDT_LANG = rdtDetectDisplayLanguage();\n"
        'let RDT_CONNECT_NATIVE_OOM_MESSAGE = "The local transcription server ran out of memory. Try a smaller model or a shorter recording.";',
        "message declaration",
    )
    replace_once(
        '  const incoming = params.get("rdt_connect_lang");\n',
        '  const incoming = params.get("rdt_connect_lang");\n'
        '  const incomingNativeOomMessage = params.get("rdt_connect_native_oom_message");\n'
        '  if (incomingNativeOomMessage && incomingNativeOomMessage.length <= 240\n'
        "      && !/[" + chr(92) + "u0000-" + chr(92) + "u001f]/.test(incomingNativeOomMessage)) {\n",
        '    RDT_CONNECT_NATIVE_OOM_MESSAGE = incomingNativeOomMessage;\n'
        '  }\n',
        "query message validation",
    )
    replace_once(
        '  if (params.has("rdt_connect_lang")) {\n',
        '  if (params.has("rdt_connect_lang") || params.has("rdt_connect_native_oom_message")) {\n',
        "query cleanup condition",
    )
    replace_once(
        '    params.delete("rdt_connect_lang");\n',
        '    params.delete("rdt_connect_lang");\n'
        '    params.delete("rdt_connect_native_oom_message");\n',
        "query cleanup",
    )

    helpers = (
        "function rdtIsNativeServerOutOfMemory(status, responseText) {\n"
        "  if (Number(status) !== 503) return false;\n"
        '  let detail = String(responseText || "");\n'
        "  try {\n"
        "    const payload = JSON.parse(detail);\n"
        "    if (payload && payload.detail) detail = String(payload.detail);\n"
        "  } catch (e) {}\n"
        "  return /out of memory/i.test(detail);\n"
        "}\n"
        "function rdtNativeServerOutOfMemoryMessage() {\n"
        "  return RDT_CONNECT_NATIVE_OOM_MESSAGE;\n"
        "}\n\n"
    )
    replace_once(
        "async function transcribeBatch(blob, durEstimate, runOptions={}){",
        helpers + "async function transcribeBatch(blob, durEstimate, runOptions={}){",
        "helper insertion",
    )
    replace_once(
        "          : _httpStatus >= 500",
        "          : _httpStatus === 503 && /out of memory/i.test(_serverDetail)\n"
        "              ? rdtNativeServerOutOfMemoryMessage()\n"
        "          : _httpStatus >= 500",
        "batch transcription 503 mapping",
    )
    replace_once(
        '      if(!resp.ok){\n        const t=await resp.text();\n        if(!isCurrent()) return;\n        throw new Error(resp.status+" "+t.slice(0,200));\n      }',
        '      if(!resp.ok){\n        const t=await resp.text();\n        if(!isCurrent()) return;\n        if(rdtIsNativeServerOutOfMemory(resp.status,t)) {\n          throw new Error("RDT_NATIVE_SERVER_OUT_OF_MEMORY");\n        }\n        throw new Error(resp.status+" "+t.slice(0,200));\n      }',
        'live response mapping',
    )
    replace_once(
        '    }catch(e){\n      if(isCurrent() && e && e.name!=="AbortError"){\n        setError("LIVE chunk failed: "+(e.message||"").slice(0,80));\n        setTimeout(()=>setError(""),2500);\n      }\n    }',
        '    }catch(e){\n      if(isCurrent() && e && e.name!=="AbortError"){\n        if(e.message === "RDT_NATIVE_SERVER_OUT_OF_MEMORY") {\n          setError(rdtNativeServerOutOfMemoryMessage());\n        } else {\n          setError("LIVE chunk failed: "+(e.message||"").slice(0,80));\n          setTimeout(()=>setError(""),2500);\n        }\n      }\n    }',
        'live catch mapping',
    )

    required = (
        "RDT_CONNECT_NATIVE_OOM_MESSAGE",
        'params.get("rdt_connect_native_oom_message")',
        'params.delete("rdt_connect_native_oom_message")',
        "function rdtIsNativeServerOutOfMemory(",
        "function rdtNativeServerOutOfMemoryMessage()",
        '_httpStatus === 503 && /out of memory/i.test(_serverDetail)',
        'rdtIsNativeServerOutOfMemory(resp.status,t)',
        "RDT_NATIVE_SERVER_OUT_OF_MEMORY",
        "setError(rdtNativeServerOutOfMemoryMessage())",
    )
    missing = [marker for marker in required if marker not in document]
    if missing:
        fail("native OOM bridge output incomplete: " + ", ".join(missing))
    return document


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--repo-root", required=True)
    parser.add_argument("--web-root", required=True)
    parser.add_argument("--notices", required=True)
    args = parser.parse_args()

    repo = pathlib.Path(args.repo_root).resolve()
    web = pathlib.Path(args.web_root).resolve()
    notices = pathlib.Path(args.notices).resolve()
    vendor = repo / "rdt_connect/vendor/rdt-offline-runtime"
    runtime = vendor / "runtime-assets-v1"
    compat = vendor / COMPAT_NAME
    manifest_path = runtime / "runtime-manifest.json"
    destination = web / "assets/rdt-offline-runtime"
    notice_destination = notices / "rdt-offline-runtime"

    if not web.is_dir() or not (web / "worker.js").is_file():
        fail(f"prepared web directory or worker.js missing: {web}")
    if not (web / "assets").is_dir():
        fail("prepared web assets directory is missing")
    if not notices.is_dir():
        fail(f"third-party notices directory must already exist: {notices}")
    if destination.exists() or notice_destination.exists():
        fail("runtime destination already exists; nothing overwritten")
    if not manifest_path.is_file() or not compat.is_file():
        fail("pinned runtime manifest or compatibility module is missing")

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != "rdt-offline-runtime-v1":
        fail("unexpected runtime manifest schema")
    if sha256(compat) != manifest.get("compatibility_module_sha256"):
        fail("compatibility module SHA-256 differs from pinned manifest")

    for entry in manifest.get("runtime_files", []):
        relative = pathlib.PurePosixPath(entry["path"])
        if relative.is_absolute() or ".." in relative.parts:
            fail(f"unsafe runtime manifest path: {relative}")
        source = runtime.joinpath(*relative.parts).resolve()
        if runtime.resolve() not in source.parents or not source.is_file():
            fail(f"missing runtime file: {relative}")
        if source.stat().st_size != entry["bytes"] or sha256(source) != entry["sha256"]:
            fail(f"runtime file hash/size mismatch: {relative}")

    # Confirm the staged worker still matches the authoritative Alpha source
    # before applying the explicitly recorded offline-runtime transformation.
    embedded_manifest_path = web.parent / "rdt_voice_web_manifest.json"
    if not embedded_manifest_path.is_file():
        fail(f"embedded RDT Voice manifest is missing: {embedded_manifest_path}")
    embedded_manifest = json.loads(embedded_manifest_path.read_text(encoding="utf-8"))
    alpha_source_files = embedded_manifest.get("alpha_source_files")
    if not isinstance(alpha_source_files, dict):
        fail("embedded manifest lacks authoritative alpha_source_files hashes")
    source_index_sha256 = alpha_source_files.get("index.html")
    if not isinstance(source_index_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", source_index_sha256):
        fail("embedded manifest has no valid original Alpha index.html SHA-256")
    index_path = web / "index.html"
    actual_index_sha256 = sha256(index_path)
    if actual_index_sha256 != source_index_sha256:
        fail(
            "staged index.html does not match the verified Alpha source before transformation; "
            f"path={index_path}; expected manifest SHA-256={source_index_sha256}; "
            f"actual staged SHA-256={actual_index_sha256}"
        )

    # Apply the Connect-only offline marker to the hash-verified staged Alpha
    # index. Never substitute an older checked-in embedded HTML copy.
    index_html = index_path.read_text(encoding="utf-8")
    index_html = apply_connect_native_oom_bridge(index_html)
    marker = '<meta name="rdt-connect-offline-easywhisper" content="disabled">'
    if index_html.count(marker) != 0 or index_html.count("</head>") != 1:
        fail("verified Alpha index already has the offline marker or has an invalid head section")
    for guard in (
        "RDT_CONNECT_EASYWHISPER_DISABLED",
        'setEasySetupChoice("server")',
        'easySetupPath === "easy"',
        "rolandoristech.github.io/rdt-voice/"
    ):
        if guard not in index_html:
            fail(f"verified Alpha index is missing Connect protection: {guard}")
    index_html = index_html.replace("</head>", marker + "\n</head>", 1)
    index_html = patch_connect_remote_backend_origin(index_html)
    index_html = refresh_inline_script_csp(index_html)
    index_path.write_bytes(index_html.encode("utf-8"))

    source_worker_sha256 = alpha_source_files.get("worker.js")
    if not isinstance(source_worker_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", source_worker_sha256):
        fail("embedded manifest has no valid original Alpha worker.js SHA-256")
    worker_path = web / "worker.js"
    if sha256(worker_path) != source_worker_sha256:
        fail("staged worker.js does not match the verified Alpha source before transformation")
    worker = worker_path.read_text(encoding="utf-8")
    worker = patch_worker_source(worker)

    modern_transformers = runtime / "modern/transformers.min.js"
    compat_text = compat.read_text(encoding="utf-8")
    transformer_text = modern_transformers.read_text(encoding="utf-8")
    transformer_text = patch_fallback(transformer_text, modern_transformers.name)
    compat_text = patch_fallback(compat_text, compat.name)

    for text, label in ((worker, "worker.js"),
                        (transformer_text, "transformers.min.js"),
                        (compat_text, COMPAT_NAME)):
        if "cdn.jsdelivr.net" in text:
            fail(f"runtime CDN dependency remains in {label}")

    node = shutil.which("node")
    if not node:
        fail("Node.js is required for syntax validation")

    # All inputs, hashes, and text substitutions are validated before creating output.
    destination.mkdir(parents=True)
    shutil.copytree(runtime / "modern", destination / "modern")
    shutil.copytree(runtime / "legacy", destination / "legacy")
    (destination / "modern" / COMPAT_NAME).write_text(compat_text, encoding="utf-8")
    (destination / "modern/transformers.min.js").write_text(
        transformer_text, encoding="utf-8"
    )
    worker_path.write_text(worker, encoding="utf-8")

    syntax_check(worker_path, node)
    syntax_check(destination / "modern/transformers.min.js", node)
    syntax_check(destination / "modern/ort.bundle.min.mjs", node)
    syntax_check(destination / "modern/ort-wasm-simd-threaded.jsep.mjs", node)
    syntax_check(destination / "modern/ort-wasm-simd-threaded.mjs", node)
    syntax_check(destination / "modern" / COMPAT_NAME, node)
    syntax_check(destination / "legacy/ort.wasm.min.js", node)

    js_files = [p for p in destination.rglob("*")
                if p.is_file() and p.suffix in (".js", ".mjs")]
    for p in js_files:
        text = p.read_text(encoding="utf-8", errors="replace")
        if any(host in text.lower() for host in
               ("cdn.jsdelivr.net", "cdnjs.cloudflare.com", "unpkg.com")):
            fail(f"runtime CDN reference remains in {p.relative_to(destination)}")

    shutil.copytree(runtime / "licenses", notice_destination / "licenses")
    shutil.copy2(manifest_path, notice_destination / "source-runtime-manifest.json")
    (notice_destination / "NOTICE.md").write_text(
        "# RDT Voice browser runtime bundled with RDT Connect\n\n"
        "- Transformers.js 3.7.1 — Apache-2.0; license included in `licenses/`.\n"
        "- ONNX Runtime Web 1.22.0-dev.20250409-89f8206ba4 — MIT; license included in `licenses/`.\n"
        "- ONNX Runtime Web 1.17.3 WASM-only fallback — MIT; license included in `licenses/`.\n\n"
        "The runtime JavaScript and WebAssembly files are served locally by the packaged backend.\n"
        "Whisper model weights are not included by this helper; a cold offline machine may still\n"
        "need a model already available locally before it can transcribe without network access.\n",
        encoding="utf-8",
    )

    deployed = []
    for p in sorted(destination.rglob("*")):
        if p.is_file():
            deployed.append({
                "path": p.relative_to(web).as_posix(),
                "bytes": p.stat().st_size,
                "sha256": sha256(p),
            })
    bundle_manifest = {
        "schema": "rdt-offline-runtime-bundle-v1",
        "source_manifest": manifest,
        "compatibility_module_sha256": sha256(destination / "modern" / COMPAT_NAME),
        "deployed_files": deployed,
        "worker_sha256": sha256(worker_path),
        "validation": {
            "javascript_syntax": "passed",
            "runtime_cdn_references": "none found in staged runtime JS/MJS",
        },
    }
    (notice_destination / "bundle-runtime-manifest.json").write_text(
        json.dumps(bundle_manifest, indent=2) + "\n", encoding="utf-8"
    )

    # The Alpha source hashes above remain immutable. The embedded files map,
    # however, must describe the final transformed bundle actually shipped.
    final_files = {}
    for staged_file in sorted(web.rglob("*")):
        if staged_file.is_file() and staged_file.name != ".DS_Store":
            relative = staged_file.relative_to(web).as_posix()
            final_files[relative] = sha256(staged_file)

    embedded_manifest["files"] = final_files
    embedded_manifest["file_count"] = len(final_files)
    embedded_manifest["transformed_files"] = {
        "worker.js": {
            "transform": "rdt-offline-runtime-worker-v1",
            "source_sha256": source_worker_sha256,
            "staged_sha256": sha256(worker_path),
        },
        "index.html": {
            "transforms": [NATIVE_OOM_TRANSFORM, REMOTE_ORIGIN_TRANSFORM],
            "source_sha256": source_index_sha256,
            "staged_sha256": sha256(index_path),
        },
    }
    embedded_manifest["offline_runtime"] = {
        "schema": bundle_manifest["schema"],
        "manifest": "third_party_notices/rdt-offline-runtime/bundle-runtime-manifest.json",
    }
    manifest_tmp = embedded_manifest_path.with_name(
        embedded_manifest_path.name + ".tmp"
    )
    manifest_tmp.write_text(
        json.dumps(embedded_manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    os.replace(manifest_tmp, embedded_manifest_path)

    # Fail closed: verify every deployed runtime entry and reject extras.
    runtime_manifest_path = notice_destination / "bundle-runtime-manifest.json"
    saved_runtime_manifest = json.loads(runtime_manifest_path.read_text(encoding="utf-8"))
    entries = saved_runtime_manifest.get("deployed_files")
    if not isinstance(entries, list) or len(entries) != len(deployed) or not entries:
        fail("deployed runtime manifest is empty or has an unexpected entry count")

    expected_runtime = {}
    for entry in entries:
        relative = pathlib.PurePosixPath(entry.get("path", ""))
        if relative.is_absolute() or ".." in relative.parts:
            fail(f"unsafe deployed runtime path: {relative}")
        name = relative.as_posix()
        if name in expected_runtime:
            fail(f"duplicate deployed runtime path: {name}")
        expected_runtime[name] = entry

    actual_runtime = {}
    for staged_file in sorted(destination.rglob("*")):
        if staged_file.is_file():
            name = staged_file.relative_to(web).as_posix()
            actual_runtime[name] = staged_file

    if set(actual_runtime) != set(expected_runtime):
        missing = sorted(set(expected_runtime) - set(actual_runtime))
        extra = sorted(set(actual_runtime) - set(expected_runtime))
        fail(f"runtime inventory mismatch; missing={missing[:5]}, extra={extra[:5]}")

    for name, entry in expected_runtime.items():
        staged_file = web / name
        if staged_file.stat().st_size != entry.get("bytes"):
            fail(f"deployed runtime size mismatch: {name}")
        if sha256(staged_file) != entry.get("sha256"):
            fail(f"deployed runtime SHA-256 mismatch: {name}")

    if sha256(worker_path) != saved_runtime_manifest.get("worker_sha256"):
        fail("transformed worker hash differs from runtime bundle manifest")

    # Verify the complete embedded web-file inventory, not only runtime files.
    final_manifest = json.loads(embedded_manifest_path.read_text(encoding="utf-8"))
    recorded_files = final_manifest.get("files")
    if not isinstance(recorded_files, dict) or not recorded_files:
        fail("final embedded manifest has no file hashes")
    actual_files = {}
    for staged_file in sorted(web.rglob("*")):
        if staged_file.is_file() and staged_file.name != ".DS_Store":
            actual_files[staged_file.relative_to(web).as_posix()] = sha256(staged_file)
    if actual_files != recorded_files:
        fail("final embedded manifest file inventory or hashes do not match staged web tree")
    transformed = final_manifest.get("transformed_files", {})
    if transformed.get("worker.js", {}).get("staged_sha256") != sha256(worker_path):
        fail("embedded transformed worker hash does not match staged worker")
    index_transform = transformed.get("index.html", {})
    if index_transform.get("source_sha256") != source_index_sha256:
        fail("embedded index source hash differs from canonical R99")
    if index_transform.get("transforms") != [NATIVE_OOM_TRANSFORM, REMOTE_ORIGIN_TRANSFORM]:
        fail("embedded index transformation order or identity is invalid")
    if set(index_transform) != {"source_sha256", "staged_sha256", "transforms"}:
        fail("embedded index transformation metadata has unexpected fields")
    if index_transform.get("staged_sha256") != sha256(index_path):
        fail("embedded transformed index hash does not match staged index")
    if index_path.read_text(encoding="utf-8").count('<meta name="rdt-connect-offline-easywhisper" content="disabled">') != 1:
        fail("offline EasyWhisper marker must occur exactly once in staged index.html")
    staged_index = index_path.read_text(encoding="utf-8")
    if staged_index.count(REMOTE_ORIGIN_MARKER) != 1 or "function rdtDefaultBackendUrl(" not in staged_index:
        fail("Connect remote-origin transformation is missing from staged index.html")
    for required in (
        "RDT_CONNECT_NATIVE_OOM_MESSAGE",
        'params.get("rdt_connect_native_oom_message")',
        'params.delete("rdt_connect_native_oom_message")',
        "function rdtIsNativeServerOutOfMemory(",
        "function rdtNativeServerOutOfMemoryMessage()",
        "_httpStatus === 503 && /out of memory/i.test(_serverDetail)",
        "rdtIsNativeServerOutOfMemory(resp.status,t)",
        "RDT_NATIVE_SERVER_OUT_OF_MEMORY",
        "setError(rdtNativeServerOutOfMemoryMessage())",
    ):
        if required not in staged_index:
            fail("Connect native OOM transformation is missing: " + required)

    print(f"PASS: verified all {len(entries)} deployed runtime files and hashes")
    print(f"PASS: verified all {len(actual_files)} embedded web files and hashes")
    print("PASS: transformed worker hash matches both manifests")

    total = sum(item["bytes"] for item in deployed)
    print(f"PASS: prepared {len(deployed)} pinned runtime files ({total:,} bytes)")
    print("PASS: worker and runtime JavaScript syntax checks")
    print("PASS: no CDN references in staged worker/runtime JavaScript")
    print(f"Runtime assets: {destination}")
    print(f"Notices/manifest: {notice_destination}")

if __name__ == "__main__":
    main()
