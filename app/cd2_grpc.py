"""Minimal CloudDrive2 gRPC authentication using GetToken.

CloudDrive2 exposes a gRPC service on its HTTP port (19798 by default).  The
username/password form is validated by calling the public ``GetToken`` RPC;
the resulting JWT is not persisted unless the user explicitly wants an API
token flow.
"""

from __future__ import annotations

from urllib.parse import urlparse

import grpc
from google.protobuf import empty_pb2

from . import clouddrive_pb2, clouddrive_pb2_grpc


def _target(url: str) -> str:
    parsed = urlparse(url if "://" in url else f"http://{url}")
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 19798
    return f"{host}:{port}"


def get_token(url: str, username: str, password: str, timeout: float = 8.0) -> dict:
    target = _target(url)
    _, stub = _client(url)
    try:
        response = stub.GetToken(
            clouddrive_pb2.GetTokenRequest(
                userName=username,
                password=password,
            ),
            timeout=timeout,
        )
        if not response.success:
            raise ValueError(response.errorMessage or "CD2 用户名或密码错误")
        if not response.token:
            raise ValueError("CD2 登录成功但没有返回 token")
        expiration = ""
        if response.HasField("expiration"):
            expiration = response.expiration.ToJsonString()
        return {
            "token": response.token,
            "expiration": expiration,
            "target": target,
        }
    except grpc.RpcError as exc:
        detail = exc.details() if hasattr(exc, "details") else str(exc)
        raise ValueError(f"CD2 gRPC 登录失败：{detail}") from exc


_TOKEN_CACHE: dict[str, tuple[str, float]] = {}
_TOKEN_LOCK = __import__("threading").Lock()


def authenticate(
    url: str,
    username: str = "",
    password: str = "",
    token: str = "",
    timeout: float = 8.0,
) -> str:
    if token:
        return token
    if not (username and password):
        return ""
    target = _target(url)
    now = __import__("time").time()
    with _TOKEN_LOCK:
        cached = _TOKEN_CACHE.get(target)
        if cached and cached[1] > now:
            return cached[0]
    result = get_token(url, username, password, timeout=timeout)
    with _TOKEN_LOCK:
        _TOKEN_CACHE[target] = (result["token"], now + 300)
    return result["token"]


def _metadata(token: str):
    return (("authorization", f"Bearer {token}"),) if token else ()


# Process-wide persistent channels.  Rebuilding a channel per call costs a TCP
# + HTTP/2 handshake on every RPC; with thousands of files per scan that adds
# minutes of pure overhead and extra connection churn against the cloud
# provider behind CD2.  Channels auto-reconnect, so they are kept open.
_CHANNELS: dict[str, "grpc.Channel"] = {}
_STUBS: dict[str, object] = {}
_CHANNEL_LOCK = __import__("threading").Lock()

_CHANNEL_OPTIONS = [
    ("grpc.max_receive_message_length", 16 * 1024 * 1024),
    # Keep the connection to CD2 (same host / LAN) healthy so reused channels
    # never stall on a dead socket.
    ("grpc.keepalive_time_ms", 30_000),
    ("grpc.keepalive_timeout_ms", 10_000),
]


def _client(url: str):
    """Return the persistent (channel, stub) pair for one CD2 target."""
    target = _target(url)
    with _CHANNEL_LOCK:
        channel = _CHANNELS.get(target)
        if channel is None:
            channel = grpc.insecure_channel(target, options=_CHANNEL_OPTIONS)
            _CHANNELS[target] = channel
            _STUBS[target] = clouddrive_pb2_grpc.CloudDriveFileSrvStub(channel)
        return channel, _STUBS[target]


def reset_channel(url: str) -> None:
    """Drop the cached channel for one target (e.g. after CD2 restarted)."""
    target = _target(url)
    with _CHANNEL_LOCK:
        channel = _CHANNELS.pop(target, None)
        _STUBS.pop(target, None)
    if channel is not None:
        try:
            channel.close()
        except Exception:
            pass


def close_all_channels() -> None:
    """Close every cached channel (used on shutdown / tests)."""
    with _CHANNEL_LOCK:
        channels = list(_CHANNELS.values())
        _CHANNELS.clear()
        _STUBS.clear()
    for channel in channels:
        try:
            channel.close()
        except Exception:
            pass


def force_expire_dir_cache(
    url: str,
    path: str,
    *,
    username: str = "",
    password: str = "",
    token: str = "",
    timeout: float = 8.0,
) -> None:
    """Ask CD2 to drop its cached listing for one directory, if supported."""
    token_value = authenticate(url, username, password, token, timeout=min(timeout, 8.0))
    _, stub = _client(url)
    try:
        method = stub.ForceExpireDirCache
        method(
            clouddrive_pb2.FileRequest(path=path or "/"),
            metadata=_metadata(token_value),
            timeout=timeout,
        )
    except Exception:
        # Older CD2 builds may not expose this RPC; listing still works.
        pass

def list_subfiles(
    url: str,
    path: str,
    *,
    username: str = "",
    password: str = "",
    token: str = "",
    timeout: float = 20.0,
) -> list[dict]:
    token_value = authenticate(url, username, password, token, timeout=min(timeout, 8.0))
    _, stub = _client(url)
    try:
        replies = stub.GetSubFiles(
            clouddrive_pb2.ListSubFileRequest(path=path or "/"),
            metadata=_metadata(token_value),
            timeout=timeout,
        )
        files = []
        for reply in replies:
            for item in reply.subFiles:
                files.append({
                    "id": item.id,
                    "name": item.name,
                    "path": item.fullPathName or path,
                    "is_dir": bool(item.isDirectory) or int(item.fileType) == 0,
                    "size": int(item.size or 0),
                    "mtime": item.writeTime.seconds if item.HasField("writeTime") else 0,
                })
        return files
    except grpc.RpcError as exc:
        detail = exc.details() if hasattr(exc, "details") else str(exc)
        raise ValueError(f"CD2 目录读取失败：{detail}") from exc


def get_mount_points(
    url: str,
    *,
    username: str = "",
    password: str = "",
    token: str = "",
    timeout: float = 8.0,
) -> list[dict]:
    from google.protobuf import empty_pb2

    token_value = authenticate(url, username, password, token, timeout=timeout)
    _, stub = _client(url)
    try:
        result = stub.GetMountPoints(
            empty_pb2.Empty(),
            metadata=_metadata(token_value),
            timeout=timeout,
        )
        return [
            {
                "mount_point": item.mountPoint,
                "source_dir": item.sourceDir,
                "name": item.name,
                "is_mounted": bool(item.isMounted),
            }
            for item in result.mountPoints
        ]
    except grpc.RpcError as exc:
        detail = exc.details() if hasattr(exc, "details") else str(exc)
        raise ValueError(f"CD2 挂载点读取失败：{detail}") from exc


def _call(url: str, method: str, request, *, username="", password="", token="", timeout=20.0):
    token_value = authenticate(url, username, password, token, timeout=min(timeout, 8.0))
    _, stub = _client(url)
    try:
        result = getattr(stub, method)(
            request, metadata=_metadata(token_value), timeout=timeout
        )
        return result
    except grpc.RpcError as exc:
        detail = exc.details() if hasattr(exc, "details") else str(exc)
        raise ValueError(f"CD2 {method} 失败：{detail}") from exc


def rename_file(url: str, path: str, new_name: str, *, username="", password="", token="") -> dict:
    result = _call(
        url, "RenameFile",
        clouddrive_pb2.RenameFileRequest(theFilePath=path, newName=new_name),
        username=username, password=password, token=token,
    )
    if not result.success:
        raise ValueError(result.errorMessage or "CD2 重命名失败")
    return {"success": True, "paths": list(result.resultFilePaths)}


def move_file(url: str, paths: list[str], dest: str, *, username="", password="", token="", conflict_policy: str = "rename") -> dict:
    policy_map = {
        "skip": clouddrive_pb2.MoveFileRequest.ConflictPolicy.Skip,
        "overwrite": clouddrive_pb2.MoveFileRequest.ConflictPolicy.Overwrite,
        "rename": clouddrive_pb2.MoveFileRequest.ConflictPolicy.Rename,
    }
    result = _call(
        url, "MoveFile",
        clouddrive_pb2.MoveFileRequest(
            theFilePaths=paths,
            destPath=dest,
            conflictPolicy=policy_map.get(conflict_policy, clouddrive_pb2.MoveFileRequest.ConflictPolicy.Rename),
        ),
        username=username, password=password, token=token, timeout=60.0,
    )
    if not result.success:
        raise ValueError(result.errorMessage or "CD2 移动失败")
    return {"success": True, "paths": list(result.resultFilePaths)}


def delete_file(url: str, path: str, *, username="", password="", token="") -> dict:
    result = _call(
        url, "DeleteFile", clouddrive_pb2.FileRequest(path=path),
        username=username, password=password, token=token,
    )
    if not result.success:
        raise ValueError(result.errorMessage or "CD2 删除空目录失败")
    return {"success": True}


def create_folder(url: str, parent: str, name: str, *, username="", password="", token="") -> str:
    result = _call(
        url, "CreateFolder",
        clouddrive_pb2.CreateFolderRequest(parentPath=parent, folderName=name),
        username=username, password=password, token=token,
    )
    if not result.result.success:
        raise ValueError(result.result.errorMessage or "CD2 创建目录失败")
    return result.folderCreated.fullPathName


def find_file(url: str, path: str, *, username="", password="", token="") -> dict | None:
    from posixpath import dirname
    try:
        result = _call(
            url, "FindFileByPath",
            clouddrive_pb2.FindFileByPathRequest(parentPath=dirname(path), path=path),
            username=username, password=password, token=token,
        )
    except ValueError:
        return None
    if not result or not result.fullPathName:
        return None
    return {
        "id": result.id,
        "name": result.name,
        "path": result.fullPathName,
        "is_dir": bool(result.isDirectory) or int(result.fileType) == 0,
        "size": int(result.size or 0),
        "mtime": result.writeTime.seconds if result.HasField("writeTime") else 0,
    }


def download_url(url: str, path: str, *, username="", password="", token="", timeout=15.0) -> str:
    result = _call(
        url, "GetDownloadUrlPath",
        clouddrive_pb2.GetDownloadUrlPathRequest(path=path, preview=False),
        username=username, password=password, token=token, timeout=timeout,
    )
    base = url.rstrip("/")
    if result.directUrl:
        return result.directUrl
    value = result.downloadUrlPath
    value = value.replace("{SCHEME}", "http" if base.startswith("http://") else "https")
    value = value.replace("{HOST}", base.split("://", 1)[-1])
    value = value.replace("{PREVIEW}", "false")
    if value.startswith("/"):
        value = base + value
    return value
