"""给构建产物做 Authenticode 签名。

开发者 / 发布者统一用 Grandisoft。

两种用法：
1. 作为构建后步骤被 build.py 调用：sign_exe(exe_path)
2. 命令行单独签名：python sign.py dist/SteamPatchLibrary-windows-x64-v1.1.2.exe
   （不传路径时自动找 dist 里最新的带版本产物，再退裸名）

证书策略：
- 若存在环境变量 SIGN_PFX（指向 .pfx）且其密码 SIGN_PFX_PASS 可用，则用它签名
  （适合持有真实 CA 代码签名证书的场景）。
- 否则回退到项目内自签名证书 signing/grandisoft.pfx：
  - 文件不存在时，用 PowerShell 自动生成 CN=Grandisoft 的代码签名证书并导出为 PFX。
  - 自签名证书**仅用于开发 / 本地验证**，Windows 不信任其根，安装时仍会提示
    “未知发布者 / SmartScreen 警告”。要消除警告需向 CA（DigiCert、Sectigo 等）
    购买代码签名证书（推荐 EV 证书以获取 SmartScreen 即时信誉），导出 PFX 后
  通过 SIGN_PFX / SIGN_PFX_PASS 注入即可。
- 时间戳：仅在使用真实 CA 证书并设置了环境变量 SIGN_TIMESTAMP=1 时附加
  RFC3161 时间戳服务（/tr），让签名在证书过期后仍有效。自签名证书无需时间戳。
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# 自签名开发证书的存放位置与导出密码（仅开发用，不是真实私钥）
DEFAULT_PFX = ROOT / "signing" / "grandisoft.pfx"
DEFAULT_PFX_PASS = "grandisoft-dev"

# 真实证书使用的时间戳服务
DEFAULT_TSA = "http://timestamp.digicert.com"


def find_signtool() -> Path | None:
    """在 Windows Kits / SDK 中查找 signtool.exe（优先 x64）。"""
    base_dirs = [
        r"C:\Program Files (x86)\Windows Kits\10\bin",
        r"C:\Program Files\Windows Kits\10\bin",
    ]
    candidates: list[Path] = []
    for base in base_dirs:
        if not os.path.isdir(base):
            continue
        for ver in sorted(os.listdir(base), reverse=True):
            for arch in ("x64", "x86"):
                p = Path(base) / ver / arch / "signtool.exe"
                if p.exists():
                    candidates.append(p)
    for p in candidates:
        if "x64" in str(p):
            return p
    return candidates[0] if candidates else None


def ensure_self_signed_pfx(pfx: Path, password: str) -> None:
    """用 PowerShell 生成 CN=Grandisoft 的代码签名自签名证书并导出为 PFX。"""
    if pfx.exists():
        return
    pfx.parent.mkdir(parents=True, exist_ok=True)
    ps = f"""
    $cert = New-SelfSignedCertificate `
        -Subject "CN=Grandisoft,O=Grandisoft,C=CN" `
        -Type CodeSigningCert `
        -CertStoreLocation "Cert:\\CurrentUser\\My" `
        -KeyUsage DigitalSignature `
        -KeySpec KeyExchange `
        -NotAfter (Get-Date).AddYears(10)
    $pwd = ConvertTo-SecureString -String '{password}' -Force -AsPlainText
    Export-PfxCertificate -Cert $cert -FilePath '{pfx}' -Password $pwd | Out-Null
    Remove-Item -Path $cert.PSPath
    Write-Host "self-signed cert exported -> $cert"
    """
    subprocess.check_call(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
        shell=False,
    )


def sign_exe(
    exe: Path,
    pfx: Path | None = None,
    password: str | None = None,
    timestamp: bool = False,
) -> bool:
    """对 exe 做 SHA256 Authenticode 签名；成功返回 True。"""
    signtool = find_signtool()
    if signtool is None:
        print("警告：未找到 signtool.exe，跳过签名（程序仍可正常运行）。", flush=True)
        return False
    if not exe.exists():
        print(f"警告：待签名文件不存在：{exe}", flush=True)
        return False

    # 决定证书来源
    env_pfx = os.environ.get("SIGN_PFX")
    if env_pfx and Path(env_pfx).exists():
        pfx = Path(env_pfx)
        password = os.environ.get("SIGN_PFX_PASS", "")
        print(f"使用环境变量指定的证书签名：{pfx}", flush=True)
    else:
        if pfx is None:
            pfx = DEFAULT_PFX
        if password is None:
            password = DEFAULT_PFX_PASS
        ensure_self_signed_pfx(pfx, password)
        print(f"使用自签名证书签名（开发者 Grandisoft）：{pfx}", flush=True)

    cmd = [
        str(signtool), "sign",
        "/fd", "SHA256",
        "/f", str(pfx),
        "/p", password,
    ]
    if timestamp:
        cmd += ["/tr", DEFAULT_TSA, "/td", "SHA256"]
    cmd.append(str(exe))

    print("签名命令：", " ".join(cmd[:6] + ["***"] + cmd[8:]), flush=True)
    try:
        subprocess.check_call(cmd)
    except subprocess.CalledProcessError as exc:
        print(f"签名失败（退出码 {exc.returncode}）。", flush=True)
        return False

    # 校验签名
    verify = subprocess.run(
        [str(signtool), "verify", "/pa", str(exe)],
        capture_output=True, text=True,
    )
    out = (verify.stdout or "") + (verify.stderr or "")
    if verify.returncode == 0:
        print(f"签名校验通过（受信任）：{exe}", flush=True)
        return True
    # 自签名证书的根不受信任，verify /pa 会报 “terminated in a root certificate
    # which is not trusted”。只要签名本身已写入（不是 “No signature”），就视为成功，
    # 仅给出预期内的提醒。
    if "No signature" in out or "not signed" in out.lower():
        print("签名校验未通过：文件未签名。", out, flush=True)
        return False
    # signtool 的错误文案可能被换行拆开（如 “root\n\tcertificate which is
    # not trusted”），先折叠空白再匹配，避免误判为签名失败。
    flat = " ".join(out.split())
    if ("root certificate which is not trusted" in flat
            or "untrusted" in flat.lower()):
        print("签名已写入；但这是自签名证书，根不受系统信任（预期内）。", flush=True)
        print("  -> 安装时仍会出现“未知发布者”提示。如需消除，请使用 CA 签发的真实证书。",
              flush=True)
        return True
    print("签名校验未通过：", out, flush=True)
    return False


def _default_target() -> Path:
    """命令行不指定路径时：dist 里最新的带版本产物，再退裸名。"""
    dist = Path("dist")
    candidates = sorted(dist.glob("SteamPatchLibrary-windows-x64-v*.exe"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    if candidates:
        return candidates[0]
    return dist / "SteamPatchLibrary.exe"


if __name__ == "__main__":
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else _default_target()
    ts = os.environ.get("SIGN_TIMESTAMP", "").lower() in ("1", "true", "yes")
    ok = sign_exe(Path(target), timestamp=ts)
    sys.exit(0 if ok else 1)
