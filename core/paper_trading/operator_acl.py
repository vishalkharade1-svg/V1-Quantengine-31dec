"""Fail-closed ACL handling for the local PAPER operator database on Windows.

This module uses only the Windows security APIs through ``ctypes``. Existing
ACLs are never broadened or repaired: they must match the explicit deployment
SID policy. A new leaf directory can be created with its DACL attached at
creation time; SQLite is opened only after the containing directory and the
database file have both passed verification.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import re


class OperatorAclError(RuntimeError):
    """The configured PAPER operator database ACL is missing or unsafe."""


_SID_RE = re.compile(r"^S-1-(?:[0-9]+-)*[0-9]+$", re.IGNORECASE)
_BROAD_SIDS = frozenset({"S-1-1-0", "S-1-5-11", "S-1-5-32-545"})
_FULL_CONTROL = 0x001F01FF
# Generic file rights are mapped by the Windows object manager. Runtime
# principals need database reads/writes and SQLite sidecar creation/removal,
# but must not be able to change the ACL or owner.
_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_GENERIC_EXECUTE = 0x20000000
_FILE_DELETE_CHILD = 0x0040
# The object manager expands generic ACE bits when the descriptor is applied.
# These are the resulting FILE_GENERIC_* masks for directories and files.
_RUNTIME_DIRECTORY_MASK = 0x001201FF
_RUNTIME_FILE_MASK = 0x0012019F
_OI_CI = 0x03
_INHERITED_ACE = 0x10
_ACCESS_ALLOWED_ACE_TYPE = 0
_TOKEN_QUERY = 0x0008
_TOKEN_USER = 1
_SE_FILE_OBJECT = 1
_OWNER_SECURITY_INFORMATION = 0x00000001
_DACL_SECURITY_INFORMATION = 0x00000004
_PROTECTED_DACL_SECURITY_INFORMATION = 0x80000000
_SE_DACL_PROTECTED = 0x1000
_ACL_REVISION = 2
_SECURITY_DESCRIPTOR_REVISION = 1
_FILE_ATTRIBUTE_REPARSE_POINT = 0x0400
_INVALID_FILE_ATTRIBUTES = 0xFFFFFFFF
_CREATE_NEW = 1
_FILE_ATTRIBUTE_NORMAL = 0x80
_ERROR_FILE_EXISTS = 80
_ERROR_ALREADY_EXISTS = 183


class _SidAndAttributes(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class _TokenUser(ctypes.Structure):
    _fields_ = [("User", _SidAndAttributes)]


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


class _AclSizeInformation(ctypes.Structure):
    _fields_ = [
        ("AceCount", wintypes.DWORD),
        ("AclBytesInUse", wintypes.DWORD),
        ("AclBytesFree", wintypes.DWORD),
    ]


class _AceHeader(ctypes.Structure):
    _fields_ = [
        ("AceType", ctypes.c_ubyte),
        ("AceFlags", ctypes.c_ubyte),
        ("AceSize", wintypes.WORD),
    ]


class _AccessAllowedAce(ctypes.Structure):
    _fields_ = [
        ("Header", _AceHeader),
        ("Mask", wintypes.DWORD),
        ("SidStart", wintypes.DWORD),
    ]


def _winapis():
    if os.name != "nt":
        raise OperatorAclError("Windows ACL verification is only available on Windows")
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    return advapi, kernel


def parse_sid_policy(owner_sid: str, allowed_sids: str | tuple[str, ...] | list[str]):
    """Validate and normalize explicit deployment SIDs without logging them."""
    if not isinstance(owner_sid, str) or not _SID_RE.fullmatch(owner_sid.strip()):
        raise OperatorAclError("explicit PAPER auth owner SID is required")
    owner = owner_sid.strip().upper()
    if isinstance(allowed_sids, str):
        values = allowed_sids.split(";")
    elif isinstance(allowed_sids, (tuple, list)):
        values = list(allowed_sids)
    else:
        raise OperatorAclError("explicit PAPER auth allowed-SID list is required")
    normalized = []
    for value in values:
        if not isinstance(value, str) or not _SID_RE.fullmatch(value.strip()):
            raise OperatorAclError("PAPER auth allowed-SID list is malformed")
        sid = value.strip().upper()
        if sid in _BROAD_SIDS:
            raise OperatorAclError("broad Windows principals are not permitted for PAPER auth")
        if sid not in normalized:
            normalized.append(sid)
    if not normalized:
        raise OperatorAclError("PAPER auth allowed-SID set must not be empty")
    return owner, tuple(sorted(normalized))


def _raise_last_error(message):
    code = ctypes.get_last_error()
    raise OperatorAclError(message + " (Windows security API error %d)" % code)


def _sid_from_string(advapi, sid_text):
    sid_ptr = ctypes.c_void_p()
    advapi.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
    advapi.ConvertStringSidToSidW.restype = wintypes.BOOL
    if not advapi.ConvertStringSidToSidW(sid_text, ctypes.byref(sid_ptr)):
        _raise_last_error("configured PAPER auth SID is invalid")
    return sid_ptr


def _sid_to_string(advapi, sid_ptr):
    text_ptr = wintypes.LPWSTR()
    advapi.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi.ConvertSidToStringSidW.restype = wintypes.BOOL
    if not advapi.ConvertSidToStringSidW(sid_ptr, ctypes.byref(text_ptr)):
        _raise_last_error("Windows could not inspect a PAPER auth SID")
    try:
        return text_ptr.value.upper()
    finally:
        ctypes.WinDLL("kernel32", use_last_error=True).LocalFree(ctypes.cast(text_ptr, ctypes.c_void_p))


def current_process_sid() -> str:
    """Return the current Windows token SID (used by deployment and tests)."""
    advapi, kernel = _winapis()
    token = ctypes.c_void_p()
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    advapi.OpenProcessToken.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
    advapi.OpenProcessToken.restype = wintypes.BOOL
    if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), _TOKEN_QUERY, ctypes.byref(token)):
        _raise_last_error("current Windows process identity could not be verified")
    try:
        needed = wintypes.DWORD(0)
        advapi.GetTokenInformation.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
        advapi.GetTokenInformation.restype = wintypes.BOOL
        advapi.GetTokenInformation(token, _TOKEN_USER, None, 0, ctypes.byref(needed))
        if not needed.value:
            _raise_last_error("current Windows process identity could not be verified")
        buffer = ctypes.create_string_buffer(needed.value)
        if not advapi.GetTokenInformation(token, _TOKEN_USER, buffer, needed, ctypes.byref(needed)):
            _raise_last_error("current Windows process identity could not be verified")
        user = ctypes.cast(buffer, ctypes.POINTER(_TokenUser)).contents
        return _sid_to_string(advapi, user.User.Sid)
    finally:
        kernel.CloseHandle(token)


def _path_is_safe_local(path: Path, *, must_exist: bool):
    if not path.is_absolute() or str(path).startswith("\\\\") or not path.drive:
        raise OperatorAclError("PAPER auth database path must be an absolute local path")
    full = Path(os.path.abspath(str(path)))
    advapi, kernel = _winapis()
    kernel.GetFileAttributesW.argtypes = [wintypes.LPCWSTR]
    kernel.GetFileAttributesW.restype = wintypes.DWORD
    current = full
    chain = []
    while current != Path(current.anchor):
        chain.append(current)
        current = current.parent
    for item in chain:
        attrs = kernel.GetFileAttributesW(str(item))
        if attrs == _INVALID_FILE_ATTRIBUTES:
            if must_exist or item != full:
                _raise_last_error("PAPER auth path component is missing or inaccessible")
            continue
        if attrs & _FILE_ATTRIBUTE_REPARSE_POINT:
            raise OperatorAclError("PAPER auth path contains a reparse point")
    return full


def _security_descriptor(owner_sid, allowed_sids, ace_flags):
    advapi, _kernel = _winapis()
    sd = ctypes.create_string_buffer(1024)
    # Keep the allocation DWORD-aligned and well below the WORD-sized maximum
    # represented by ACL.AclSize. The configured SID list is small and bounded
    # by the deployment configuration.
    acl = ctypes.create_string_buffer(4096)
    advapi.InitializeSecurityDescriptor.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    advapi.InitializeSecurityDescriptor.restype = wintypes.BOOL
    advapi.InitializeAcl.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]
    advapi.InitializeAcl.restype = wintypes.BOOL
    advapi.AddAccessAllowedAceEx.argtypes = [
        ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
        ctypes.c_void_p,
    ]
    advapi.AddAccessAllowedAceEx.restype = wintypes.BOOL
    advapi.SetSecurityDescriptorOwner.argtypes = [
        ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL,
    ]
    advapi.SetSecurityDescriptorOwner.restype = wintypes.BOOL
    advapi.SetSecurityDescriptorDacl.argtypes = [
        ctypes.c_void_p, wintypes.BOOL, ctypes.c_void_p, wintypes.BOOL,
    ]
    advapi.SetSecurityDescriptorDacl.restype = wintypes.BOOL
    advapi.SetSecurityDescriptorControl.argtypes = [
        ctypes.c_void_p, wintypes.WORD, wintypes.WORD,
    ]
    advapi.SetSecurityDescriptorControl.restype = wintypes.BOOL
    if not advapi.InitializeSecurityDescriptor(sd, _SECURITY_DESCRIPTOR_REVISION):
        _raise_last_error("PAPER auth security descriptor could not be initialized")
    if not advapi.InitializeAcl(acl, len(acl), _ACL_REVISION):
        _raise_last_error("PAPER auth DACL could not be initialized")
    allocated = []
    owner_ptr = _sid_from_string(advapi, owner_sid)
    allocated.append(owner_ptr)
    principals = [(owner_sid, _FULL_CONTROL, ace_flags)]
    runtime_mask = (_GENERIC_READ | _GENERIC_WRITE | _GENERIC_EXECUTE | _FILE_DELETE_CHILD
                    if ace_flags == _OI_CI else _GENERIC_READ | _GENERIC_WRITE)
    principals.extend((sid_text, runtime_mask, ace_flags) for sid_text in allowed_sids
                      if sid_text != owner_sid)
    for sid_text, access_mask, flags in principals:
        sid_ptr = _sid_from_string(advapi, sid_text)
        allocated.append(sid_ptr)
        if not advapi.AddAccessAllowedAceEx(acl, _ACL_REVISION, flags,
                                            access_mask, sid_ptr):
            _raise_last_error("PAPER auth DACL could not be constructed")
    if not advapi.SetSecurityDescriptorOwner(sd, owner_ptr, False):
        _raise_last_error("PAPER auth owner could not be set")
    if not advapi.SetSecurityDescriptorDacl(sd, True, acl, False):
        _raise_last_error("PAPER auth DACL could not be attached")
    if not advapi.SetSecurityDescriptorControl(sd, _SE_DACL_PROTECTED, _SE_DACL_PROTECTED):
        _raise_last_error("PAPER auth DACL inheritance could not be disabled")
    return sd, acl, allocated


def _inspect_object(path: Path):
    advapi, kernel = _winapis()
    owner = ctypes.c_void_p()
    dacl = ctypes.c_void_p()
    descriptor = ctypes.c_void_p()
    advapi.GetNamedSecurityInfoW.argtypes = [
        wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
    code = advapi.GetNamedSecurityInfoW(
        str(path), _SE_FILE_OBJECT,
        _OWNER_SECURITY_INFORMATION | _DACL_SECURITY_INFORMATION,
        ctypes.byref(owner), None, ctypes.byref(dacl), None,
        ctypes.byref(descriptor),
    )
    if code != 0:
        raise OperatorAclError("PAPER auth ACL could not be inspected (Windows security API error %d)" % code)
    try:
        control = wintypes.WORD(0)
        revision = wintypes.DWORD(0)
        if not advapi.GetSecurityDescriptorControl(descriptor, ctypes.byref(control), ctypes.byref(revision)):
            _raise_last_error("PAPER auth ACL control flags could not be inspected")
        present = wintypes.BOOL(False)
        defaulted = wintypes.BOOL(False)
        dacl_ptr = ctypes.c_void_p()
        if not advapi.GetSecurityDescriptorDacl(descriptor, ctypes.byref(present),
                                               ctypes.byref(dacl_ptr), ctypes.byref(defaulted)):
            _raise_last_error("PAPER auth DACL could not be inspected")
        if not present.value or not dacl_ptr.value:
            raise OperatorAclError("PAPER auth path has a null or missing DACL")
        info = _AclSizeInformation()
        if not advapi.GetAclInformation(dacl_ptr, ctypes.byref(info), ctypes.sizeof(info), 2):
            _raise_last_error("PAPER auth DACL entries could not be inspected")
        ace_rows = []
        for index in range(info.AceCount):
            ace_ptr = ctypes.c_void_p()
            if not advapi.GetAce(dacl_ptr, index, ctypes.byref(ace_ptr)):
                _raise_last_error("PAPER auth DACL entry could not be inspected")
            header = ctypes.cast(ace_ptr, ctypes.POINTER(_AceHeader)).contents
            if header.AceType != _ACCESS_ALLOWED_ACE_TYPE:
                raise OperatorAclError("PAPER auth DACL contains a deny or unsupported ACE")
            ace = ctypes.cast(ace_ptr, ctypes.POINTER(_AccessAllowedAce)).contents
            sid_ptr = ctypes.c_void_p(ace_ptr.value + _AccessAllowedAce.SidStart.offset)
            ace_rows.append({
                "sid": _sid_to_string(advapi, sid_ptr),
                "mask": int(ace.Mask),
                "flags": int(header.AceFlags),
            })
        return {
            "owner": _sid_to_string(advapi, owner),
            "dacl_protected": bool(control.value & _SE_DACL_PROTECTED),
            "aces": ace_rows,
        }
    finally:
        if descriptor:
            kernel.LocalFree(descriptor)


def _verify_path_acl(path: Path, *, owner: str, allowed: tuple[str, ...], kind: str,
                     require_runtime_identity: bool = True):
    observed = _inspect_object(path)
    if observed["owner"] != owner:
        raise OperatorAclError("PAPER auth path owner does not match configured owner SID")
    process_sid = current_process_sid()
    if require_runtime_identity and process_sid not in allowed:
        raise OperatorAclError("current Windows process SID is not authorized for PAPER auth")
    if not require_runtime_identity and process_sid != owner:
        raise OperatorAclError("only the configured PAPER auth owner may provision its directory")
    if not observed["dacl_protected"]:
        raise OperatorAclError("PAPER auth DACL is not protected from inherited permissions")
    expected_flags = _OI_CI if kind == "directory" else 0
    aces = observed["aces"]
    runtime_mask = (_RUNTIME_DIRECTORY_MASK if kind == "directory"
                    else _RUNTIME_FILE_MASK)
    expected = {owner: (_FULL_CONTROL, expected_flags)}
    for sid in allowed:
        if sid != owner:
            expected[sid] = (runtime_mask, expected_flags)
    if len(aces) != len(expected):
        raise OperatorAclError("PAPER auth DACL does not exactly match the configured principal set")
    actual = {}
    for ace in aces:
        if ace["sid"] not in expected or (ace["mask"], ace["flags"]) != expected[ace["sid"]]:
            raise OperatorAclError("PAPER auth DACL contains an unauthorized or incomplete ACE")
        actual[ace["sid"]] = (ace["mask"], ace["flags"])
    if len(actual) != len(aces) or actual != expected:
        raise OperatorAclError("PAPER auth DACL does not exactly match the configured principal set")


def _create_directory(path: Path, *, owner: str, allowed: tuple[str, ...]):
    advapi, kernel = _winapis()
    descriptor, acl, allocated = _security_descriptor(owner, allowed, _OI_CI)
    attrs = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes),
                                ctypes.cast(descriptor, ctypes.c_void_p), False)
    kernel.CreateDirectoryW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_SecurityAttributes)]
    kernel.CreateDirectoryW.restype = wintypes.BOOL
    if not kernel.CreateDirectoryW(str(path), ctypes.byref(attrs)):
        _raise_last_error("protected PAPER auth directory could not be created")
    # Keep descriptor, ACL and converted SID allocations alive until the API returns.
    del advapi, acl, allocated


def provision_auth_directory(path: str | Path, *, owner_sid: str,
                             allowed_sids: str | tuple[str, ...] | list[str]):
    """Create a new leaf directory with a protected DACL; never rewrite one."""
    owner, allowed = parse_sid_policy(owner_sid, allowed_sids)
    target = Path(path)
    if not target.is_absolute() or not target.parent.is_dir():
        raise OperatorAclError("PAPER auth directory requires an absolute path and existing trusted parent")
    _path_is_safe_local(target.parent, must_exist=True)
    if target.exists():
        raise OperatorAclError("existing PAPER auth directory ACL will not be rewritten")
    _create_directory(target, owner=owner, allowed=allowed)
    resolved = _path_is_safe_local(target, must_exist=True)
    _verify_path_acl(resolved, owner=owner, allowed=allowed, kind="directory",
                     require_runtime_identity=False)
    return resolved


def verify_auth_database_path(path: str | Path, *, owner_sid: str,
                              allowed_sids: str | tuple[str, ...] | list[str],
                              create_database: bool = False):
    """Verify protected directory and database ACLs before SQLite opens."""
    owner, allowed = parse_sid_policy(owner_sid, allowed_sids)
    target = Path(path)
    if not target.is_absolute() or str(target).startswith("\\\\"):
        raise OperatorAclError("PAPER auth database path must be an absolute local path")
    directory = _path_is_safe_local(target.parent, must_exist=True)
    _verify_path_acl(directory, owner=owner, allowed=allowed, kind="directory")
    canonical_target = directory / target.name
    if Path(os.path.abspath(str(target))) != canonical_target:
        raise OperatorAclError("PAPER auth database path resolves outside its configured directory")
    if not target.exists():
        if not create_database:
            raise OperatorAclError("PAPER auth database is missing")
        advapi, kernel = _winapis()
        descriptor, acl, allocated = _security_descriptor(owner, allowed, 0)
        attrs = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes),
                                    ctypes.cast(descriptor, ctypes.c_void_p), False)
        kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                       ctypes.POINTER(_SecurityAttributes), wintypes.DWORD,
                                       wintypes.DWORD, ctypes.c_void_p]
        kernel.CreateFileW.restype = ctypes.c_void_p
        handle = kernel.CreateFileW(str(target), _GENERIC_READ | _GENERIC_WRITE,
                                    0, ctypes.byref(attrs), _CREATE_NEW,
                                    _FILE_ATTRIBUTE_NORMAL, None)
        if handle in (None, ctypes.c_void_p(-1).value):
            error = ctypes.get_last_error()
            if error not in (_ERROR_FILE_EXISTS, _ERROR_ALREADY_EXISTS):
                _raise_last_error("PAPER auth database could not be securely created")
        else:
            kernel.CloseHandle(handle)
        del advapi, acl, allocated
    resolved = _path_is_safe_local(target, must_exist=True)
    _verify_path_acl(resolved, owner=owner, allowed=allowed, kind="file")
    return resolved
