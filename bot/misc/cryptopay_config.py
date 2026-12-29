import json
from pathlib import Path
_PATH=Path("/app/data/cryptopay/config.json")
def update_cryptopay_runtime_config(settings):
    if not _PATH.exists(): raise RuntimeError("gomod-cryptopay config missing")
    cfg=json.loads(_PATH.read_text(encoding="utf-8"))
    cfg["assets"]=[a for a in cfg.get("assets",[]) if a.get("network")=="bsc" and a.get("symbol","").upper()=="USDT"]
    if len(cfg["assets"])!=1: raise RuntimeError("BSC USDT asset config missing")
    addr=settings.get("GOMOD_CRYPTOPAY_BSC_ADDRESS","").strip()
    if not addr.startswith("0x") or len(addr)!=42: raise ValueError("BSC address must be 42 chars")
    cfg.setdefault("invoices",{})["pay_address_bsc"]=addr
    cfg.setdefault("bsc",{})["confirmations"]=int(settings.get("GOMOD_CRYPTOPAY_CONFIRMATIONS","15"))
    cfg["bsc"]["use_finalized_tag"]=False
    cfg.setdefault("webhook",{})["url"]="http://bot:9090/payment/gomod-cryptopay/webhook"
    cfg["webhook"]["secret"]=settings.get("GOMOD_CRYPTOPAY_WEBHOOK_SECRET","")
    tmp=_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    tmp.chmod(0o644)
    tmp.replace(_PATH)
    _PATH.chmod(0o644)
