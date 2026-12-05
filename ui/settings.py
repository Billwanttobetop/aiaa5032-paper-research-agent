"""Local-only user credentials. No read API returns a secret value."""
import os
import tempfile
from pathlib import Path


def save_api_key(env_path, api_key):
    if not isinstance(api_key,str): raise ValueError("请输入密钥")
    api_key=api_key.strip()
    if len(api_key)>512 or any(c.isspace() for c in api_key): raise ValueError("密钥格式不正确")
    path=Path(env_path)
    lines=path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    lines=[line for line in lines if not line.lstrip().startswith("DEEPSEEK_API_KEY=")]
    if api_key: lines.append("DEEPSEEK_API_KEY="+api_key)
    fd,name=tempfile.mkstemp(prefix=".env.",suffix=".tmp",dir=path.parent)
    temporary=Path(name)
    with os.fdopen(fd,"w",encoding="utf-8") as stream:stream.write("\n".join(lines)+"\n")
    os.chmod(temporary,0o600);temporary.replace(path)
    os.environ["DEEPSEEK_API_KEY"]=api_key
    return {"configured":bool(api_key)}
