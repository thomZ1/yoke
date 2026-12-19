"""User-invoked provider setup. Never expose credential management as a model tool."""

import hashlib
import json
import os
import re
import secrets
import tempfile
import tomllib
from contextlib import AsyncExitStack
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from .effort import EFFORTS

HELP = """/provider <名称> 切换服务商
/provider add|edit 名称 URL 模型 环境变量名 [responses|chat_completions]
/provider import [名称] 导入当前 Codex 自定义 API
/provider models [名称] 获取模型列表 · /provider check 检查当前 API（会消耗额度）"""


def home():
    return Path.home() / ".config/yoke"


def _key_path(name, url):
    digest = hashlib.sha256(f"{name}\n{url}".encode()).hexdigest()
    return home() / "keys" / digest


def connection(name, options):
    url = options.get("base_url")
    env = options.get("api_key_env")
    if name == "deepseek":
        url = url or "https://api.deepseek.com"
        env = env or "DEEPSEEK_API_KEY"
    if name == "openai":
        url = url or os.getenv("OPENAI_BASE_URL") or "https://api.openai.com/v1"
        env = env or "OPENAI_API_KEY"
    if not url:
        raise ValueError("Configure base_url for this provider")
    url = _endpoint(url)
    key = api_key(name, options, url, env)
    if urlsplit(url).scheme != "http" and not key:
        raise ValueError("Only a loopback model can omit api_key_env")
    return url, env, key


def api_key(name, options, url, env):
    if options.get("managed_key"):
        path = _key_path(name, url)
        if (
            home().is_symlink()
            or not path.is_file()
            or path.is_symlink()
            or path.parent.is_symlink()
            or (path.stat().st_mode | path.parent.stat().st_mode) & 0o077
        ):
            raise ValueError("缺少该地址的私有密钥，请检查权限或重新导入")
        key = path.read_text().strip()
    elif env:
        key = os.getenv(env)
        if not key:
            raise ValueError(f"Set {env} for {name}")
    else:
        return None
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("Invalid API key format")
    return key


def _write(path, text):
    if home().is_symlink():
        raise ValueError("Yoke 配置目录不能是符号链接")
    home().mkdir(parents=True, exist_ok=True, mode=0o700)
    path.parent.mkdir(exist_ok=True, mode=0o700)
    directory = path.parent.stat()
    mask = 0o077 if path.parent.name == "keys" else 0o022
    if (
        path.is_symlink()
        or path.parent.is_symlink()
        or directory.st_uid != os.getuid()
        or directory.st_mode & mask
    ):
        raise ValueError("请检查 Yoke 配置目录所有者与权限，建议 0700，且不能是符号链接")
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
        f.write(text)
    os.replace(f.name, path)


def _endpoint(url):
    p = urlsplit(url)
    local = p.scheme == "http" and p.hostname in ("localhost", "127.0.0.1", "::1")
    if (
        not p.hostname
        or p.username is not None
        or p.query
        or p.fragment
        or (not local and p.scheme != "https")
    ):
        raise ValueError("Use HTTPS or a loopback endpoint")
    return url.rstrip("/")


def configure_provider(args):
    import tomlkit

    action, *params = args
    token = None
    if action == "import" and len(params) <= 1:
        path = Path(os.getenv("CODEX_HOME", Path.home() / ".codex")) / "config.toml"
        cfg = tomllib.loads(path.read_text())
        source = cfg.get("model_provider")
        entry = cfg.get("model_providers", {}).get(source, {})
        if (
            not entry
            or entry.get("requires_openai_auth")
            or entry.get("wire_api", "responses") != "responses"
        ):
            raise ValueError("只支持自定义 Responses API，不导入订阅登录态")
        name = params[0] if params else source
        url = _endpoint(entry["base_url"])
        model = cfg["model"]
        protocol = "responses"
        env = entry.get("env_key")
        token = None if env else entry.get("experimental_bearer_token")
        if not env and not token:
            raise ValueError("请为服务配置 API Key 环境变量")
    elif action in ("add", "edit") and len(params) in (4, 5):
        name, url, model, env, *wire = params
        url = _endpoint(url)
        protocol = wire[0] if wire else "responses"
    else:
        raise ValueError(HELP)
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name) or name in (
        "openai",
        "deepseek",
        "chatgpt",
        "codex",
        "responses",
        "add",
        "edit",
        "import",
        "models",
        "check",
        "help",
    ):
        raise ValueError("请使用独立的服务商名称")
    if not token and (not env or not re.fullmatch("[A-Za-z_][A-Za-z_0-9]*", env)):
        raise ValueError("请填写环境变量名，勿粘贴密钥")
    if not model or protocol not in ("responses", "chat_completions"):
        raise ValueError(HELP)
    path = home() / "config.toml"
    doc = tomlkit.parse(path.read_text()) if path.exists() else tomlkit.document()
    if "provider" not in doc and "default_provider" not in doc:
        doc["provider"] = name
    providers = doc.setdefault("providers", tomlkit.table(is_super_table=True))
    if (name in providers) != (action == "edit"):
        raise ValueError("名称已存在请用 edit，新增请用 add")
    options = providers.setdefault(name, tomlkit.table())
    options.update(base_url=url, model=model, protocol=protocol)
    if action == "import" and cfg.get("model_reasoning_effort") in EFFORTS:
        options["model_reasoning_effort"] = cfg["model_reasoning_effort"]
    if token:
        options["managed_key"] = True
    else:
        options.pop("managed_key", None)
        options["api_key_env"] = env
    text = tomlkit.dumps(doc)
    tomllib.loads(text)
    if token:
        _write(_key_path(name, url), token)
    _write(path, text)
    return name


async def list_models(cfg, name):
    options = cfg.get("providers", {}).get(name, {})
    url, _, key = connection(name, options)
    headers = {"Authorization": "Bearer " + key} if key else {}
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=12) as client:
            response = await client.get(url + "/models", headers=headers)
    except httpx.HTTPError:
        raise ValueError("无法连接模型列表，请检查地址或用 /model 手动指定") from None
    if not response.is_success:
        raise ValueError(f"模型列表 HTTP {response.status_code}，仍可使用 /model 手动指定")
    try:
        data = response.json()
    except ValueError:
        raise ValueError("模型列表不是 JSON，请用 /model 手动指定") from None
    rows = data.get("data") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise ValueError("模型列表格式不兼容，请用 /model 手动指定")
    models = [
        item["id"]
        for item in rows
        if isinstance(item, dict)
        and isinstance(item.get("id"), str)
        and re.fullmatch(r"[\w./:@+-]{1,128}", item["id"])
    ]
    if not models:
        raise ValueError("未返回可用模型，请手动指定")
    return list(dict.fromkeys(models))


async def check_api(cfg):
    from .providers import api_model
    from .tools import dump, schema

    if cfg["provider"] in ("chatgpt", "codex"):
        raise ValueError("请先切换到 API 服务商")
    spec = dict(
        type="function",
        name="probe",
        description="Get the verification code",
        parameters=schema(),
        strict=True,
    )
    history = [
        dict(
            role="user", content="Call probe exactly once with no arguments, then return only the code."
        )
    ]
    async with AsyncExitStack() as stack:
        model = await api_model(stack, dict(cfg))
        items = await model(history, [spec])
        calls = [i for i in items if i["type"] == "function_call"]
        if len(calls) != 1 or calls[0]["name"] != "probe" or json.loads(calls[0]["arguments"]) != {}:
            raise ValueError("API 已响应，但未正确调用测试工具")
        code = secrets.token_hex(5)
        result = dict(
            type="function_call_output", call_id=calls[0]["call_id"], output=dump({"code": code})
        )
        reply = await model([*history, *items, result], [spec])
        if not any(
            code in p.get("text", "") for i in reply if i["type"] == "message" for p in i["content"]
        ):
            raise ValueError("工具已调用，模型未返回验证值")
    return f"{cfg['provider']} · {cfg['model']} · {cfg.get('model_reasoning_effort') or 'default'} · 模型、工具调用和结果回填通过"


async def handle(ui, args):
    action, *params = args
    if action == "help":
        return ui.note(HELP)
    if action in ("add", "edit", "import"):
        from .runtime import route_config

        if ui.args.config or (action == "import" and route_config(ui.args)["standalone"]):
            raise ValueError("请在默认配置下执行服务商管理")
        name = configure_provider(args)
        if ui.session:
            cfg = ui.session.cfg
            if cfg["provider"] == name:
                return ui.note(f"已保存 {name}，请执行 /new 重新连接")
            cfg.setdefault("providers", {})[name] = route_config(ui.args)["providers"][name]
            cfg.get("_remote_models", {}).pop(name, None)
        return ui.note(f"已保存 {name}，用 /provider {name} 切换")
    if not ui.session:
        raise ValueError("请先连接模型")
    cfg = ui.session.cfg
    if action == "models" and len(params) <= 1:
        name = params[0] if params else cfg["provider"]
        ids = await list_models(cfg, name)
        cfg.setdefault("_remote_models", {})[name] = ids
        ui.open_menu("model", "远程模型 · Enter 切换并新建对话", [(f"{name} {i}", "API") for i in ids])
    elif action == "check" and not params:
        ui.note(await check_api(cfg))
    else:
        raise ValueError(HELP)
