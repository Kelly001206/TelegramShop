import json
from pathlib import Path
_PATH = Path("/app/data/payment_settings.json")
_DEFAULTS = {
    "GOMOD_CRYPTOPAY_URL": "http://cryptopay:8080",
    "GOMOD_CRYPTOPAY_API_KEY": "",
    "GOMOD_CRYPTOPAY_WEBHOOK_SECRET": "",
    "GOMOD_CRYPTOPAY_BSC_ADDRESS": "",
    "GOMOD_CRYPTOPAY_CONFIRMATIONS": "15",
    "GOMOD_CRYPTOPAY_CUSTOM_TEXT": "",
    "GOMOD_CRYPTOPAY_ENABLED": "0", "GOMOD_CRYPTOPAY_BSC_ADDRESS": "", "GOMOD_CRYPTOPAY_CONFIRMATIONS": "15",
    "EASYPAY_GATEWAY": "", "EASYPAY_PID": "", "EASYPAY_KEY": "",
    "EASYPAY_NOTIFY_URL": "", "EASYPAY_RETURN_URL": "",
    "EASYPAY_CNY_PER_USDT": "7.20",
    "EASYPAY_CUSTOM_TEXT": "",
    "EASYPAY_RATE_UPDATED_AT": "",
    "MIN_TOPUP_USDT": "0.5",
    "MENU_TITLE": "🤖 欢迎来到 AI 账号商城",
    "MENU_SUBTITLE": "选择下方功能开始使用",
}
def get_payment_settings():
    data = dict(_DEFAULTS)
    try:
        if _PATH.exists():
            loaded = json.loads(_PATH.read_text(encoding="utf-8"))
            data.update({k: str(v) for k, v in loaded.items() if k in data and v is not None})
    except (OSError, ValueError, TypeError):
        pass
    return data
def save_payment_settings(values):
    _PATH.parent.mkdir(parents=True, exist_ok=True)
    data = {k: str(values.get(k, _DEFAULTS[k])).strip() for k in _DEFAULTS}
    _PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return data
