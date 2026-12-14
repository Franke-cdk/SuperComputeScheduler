"""Opt-in stable Windows updates from one public GitHub repository."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from . import __version__
from .common import MIB, atomic_json, digest, private_location, private_root, read_json


class UpdateError(ValueError):
    pass


def require(condition, reason="发布数据不符合要求，已取消更新。"):
    if not condition:
        raise UpdateError(reason)


def version(value):
    require(isinstance(value,str) and re.fullmatch(r"(?:0|[1-9][0-9]{0,4})(?:\.(?:0|[1-9][0-9]{0,4})){2}",value))
    parts = tuple(map(int,value.split(".")))
    require(max(parts) <= 65535)
    return parts


@dataclass(frozen=True)
class Channel:
    repo: str
    signer: str
    auto: bool = False

    def __post_init__(self):
        require(isinstance(self.repo,str) and re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}",self.repo)
            and ".." not in self.repo, "请使用 GitHub 的 组织名/仓库名 格式。")
        require(isinstance(self.signer,str) and re.fullmatch("[a-fA-F0-9]{64}",self.signer),
                "请从可信渠道取得 64 位发布证书 SHA-256 指纹。")
        require(type(self.auto) is bool)

    def save(self):
        atomic_json(private_root()/"updates"/"channel.json", vars(self))

    @classmethod
    def load(cls, path=None):
        if path is None and not (private_location()/"updates"/"channel.json").is_file():
            return None
        source = path or private_root()/"updates"/"channel.json"
        require(source.stat().st_size <= 4096)
        data = read_json(source)
        require(type(data) is dict and set(data) in ({"repo","signer"},{"repo","signer","auto"}))
        return cls(**data)


@contextmanager
def activity():
    """Per-user marker deleted by Windows on process exit, including abnormal exit."""
    folder = private_root()/"updates"/"active"
    folder.mkdir(parents=True,exist_ok=True)
    path = folder/(uuid.uuid4().hex+".run")
    fd = os.open(path,os.O_CREAT|os.O_EXCL|os.O_RDWR|getattr(os,"O_TEMPORARY",0),0o600)
    try:
        yield
    finally:
        os.close(fd)
        if os.name != "nt":
            path.unlink(missing_ok=True)


def busy():
    folder = private_root()/"updates"/"active"
    try:
        return any(item.name.endswith(".run") for item in folder.iterdir())
    except FileNotFoundError:
        return False


class Redirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        url = urlsplit(newurl)
        require(url.scheme == "https" and url.netloc in {
            "github.com","api.github.com","objects.githubusercontent.com","release-assets.githubusercontent.com"
        }, "下载发生不可信跳转，已停止。")
        return super().redirect_request(req,fp,code,msg,headers,newurl)


def fetch(url):
    request = Request(url,headers={"User-Agent":"SuperComputeScheduler-Updater",
                                   "Accept":"application/json" if url.startswith("https://api.github.com/") else "*/*"})
    return build_opener(ProxyHandler({}),Redirect()).open(request,timeout=18)


@dataclass(frozen=True)
class Installer:
    channel: Channel
    release: str
    size: int
    sha: str

    def __post_init__(self):
        require(version(self.release) > version(__version__))
        require(type(self.size) is int and 0 < self.size <= 100*MIB)
        require(isinstance(self.sha,str) and re.fullmatch("[0-9a-f]{64}",self.sha))

    @property
    def name(self):
        return f"SuperComputeScheduler-{self.release}-win-x64-Setup.exe"

    @property
    def url(self):
        return f"https://github.com/{self.channel.repo}/releases/download/v{self.release}/{self.name}"

    @property
    def path(self):
        return private_root()/"updates"/"downloads"/self.sha/self.name

    def verify(self, path):
        require(path.is_file() and not path.is_symlink() and path.stat().st_size == self.size
                and digest(path) == self.sha,"文件大小或 SHA-256 不符，拒绝安装。")
        verify_windows(path,self.channel.signer,self.release)

    def stage(self):
        target = self.path
        if target.is_file() and target.stat().st_size == self.size and digest(target)==self.sha:
            self.verify(target)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=target.parent) as temp:
            candidate = Path(temp)/self.name
            with fetch(self.url) as src, candidate.open("xb") as out:
                remaining = self.size
                while remaining:
                    part = src.read(min(remaining, MIB))
                    require(0 < len(part) <= remaining, "下载中断，保留原版本。")
                    out.write(part)
                    remaining -= len(part)
                require(not src.read(1),"下载大小异常，已丢弃。")
            self.verify(candidate)
            os.replace(candidate,target)

    def install(self):
        require(not busy(),"请先完成任务并关闭其他工作窗口。")
        require(Channel.load()==self.channel,"更新源已更改，请重新检查。")
        self.verify(self.path)
        require(not busy(),"检测到工作窗口，请稍后再试。")
        subprocess.Popen([str(self.path)], cwd=self.path.parent)


def latest(channel):
    with fetch(f"https://api.github.com/repos/{channel.repo}/releases/latest") as stream:
        raw = stream.read(MIB+1)
    require(len(raw) <= MIB)
    data = json.loads(raw)
    require(isinstance(data,dict) and data.get("draft") is False and data.get("prerelease") is False)
    tag = data.get("tag_name")
    require(isinstance(tag,str) and tag.startswith("v"))
    number = tag[1:]
    if version(number) <= version(__version__):
        return None
    require(type(data.get("assets")) is list)
    name = f"SuperComputeScheduler-{number}-win-x64-Setup.exe"
    items = [a for a in data["assets"] if isinstance(a,dict) and a.get("name")==name]
    require(len(items)==1,"该版本缺少唯一的 Windows x64 安装包。")
    item = items[0]
    checksum = item.get("digest")
    require(item.get("state")=="uploaded" and isinstance(checksum,str) and checksum.startswith("sha256:"))
    installer = Installer(channel,number,item.get("size"),checksum[7:])
    require(item.get("browser_download_url")==installer.url,"安装包来源与订阅仓库不符。")
    return installer


# Only constant code is evaluated. The path is data, never interpolated into a command.
_CHECK = r"""
$ErrorActionPreference='Stop'
$file=$env:SCS_UPDATE_FILE
$s=Get-AuthenticodeSignature -LiteralPath $file
if ($s.Status -ne 'Valid' -or !$s.SignerCertificate) {exit 3}
$v=[System.Diagnostics.FileVersionInfo]::GetVersionInfo($file)
if ($v.ProductName -cne 'SuperComputeScheduler' -or $v.FileDescription -cne 'SuperComputeScheduler Windows Setup') {exit 4}
$sha=[System.Security.Cryptography.SHA256]::Create()
[BitConverter]::ToString($sha.ComputeHash($s.SignerCertificate.RawData)).Replace('-','')
$v.ProductVersion
"""


def verify_windows(path, pin, number):
    require(os.name=="nt","自动更新仅支持 Windows 安装版。")
    exe = Path(os.environ["SystemRoot"])/"System32"/"WindowsPowerShell"/"v1.0"/"powershell.exe"
    result = subprocess.run([str(exe),"-NoProfile","-NonInteractive","-Command",_CHECK],
                            env=dict(os.environ,SCS_UPDATE_FILE=str(path)),cwd=exe.parent,
                            capture_output=True,timeout=45,creationflags=subprocess.CREATE_NO_WINDOW)
    require(result.returncode==0 and result.stdout.decode("ascii","replace").strip().splitlines()
            == [pin.upper(),number],"签名无效，或发布证书、产品与版本不匹配。拒绝安装。")
