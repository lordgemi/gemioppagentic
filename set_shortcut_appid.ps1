# Stamp a Windows app ID on a shortcut (.lnk), so a pinned shortcut and the
# running NAG-Translate window share ONE taskbar button. The app sets the same
# ID on itself at startup (gui.install_app_icon); without it on the shortcut,
# Windows shows the pin and the running window as two different apps.
#   powershell -ExecutionPolicy Bypass -File set_shortcut_appid.ps1 -Shortcut "...\NAG-Translate.lnk"
param(
    [Parameter(Mandatory = $true)][string]$Shortcut,
    [string]$AppId = "lordgemi.NAGTranslate"
)
$ErrorActionPreference = "Stop"
if (-not ("NagShortcut.AppId" -as [type])) {
    Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
namespace NagShortcut {
  [StructLayout(LayoutKind.Sequential, Pack = 4)]
  public struct PropertyKey { public Guid fmtid; public uint pid; }
  [StructLayout(LayoutKind.Explicit)]
  public struct PropVariant {
    [FieldOffset(0)] public ushort vt;
    [FieldOffset(8)] public IntPtr p;
  }
  [ComImport, Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
  public interface IPropertyStore {
    int GetCount(out uint c);
    int GetAt(uint i, out PropertyKey k);
    int GetValue(ref PropertyKey k, out PropVariant v);
    int SetValue(ref PropertyKey k, ref PropVariant v);
    int Commit();
  }
  public static class AppId {
    [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
    static extern void SHGetPropertyStoreFromParsingName(string path, IntPtr bc, int flags,
        ref Guid iid, [MarshalAs(UnmanagedType.Interface)] out IPropertyStore store);
    public static void Set(string lnk, string id) {
      Guid iid = typeof(IPropertyStore).GUID;
      IPropertyStore store;
      SHGetPropertyStoreFromParsingName(lnk, IntPtr.Zero, 2 /* GPS_READWRITE */, ref iid, out store);
      PropertyKey key = new PropertyKey();
      key.fmtid = new Guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"); key.pid = 5;   // System.AppUserModel.ID
      PropVariant v = new PropVariant(); v.vt = 31; /* VT_LPWSTR */ v.p = Marshal.StringToCoTaskMemUni(id);
      try {
        int hr = store.SetValue(ref key, ref v); if (hr != 0) Marshal.ThrowExceptionForHR(hr);
        hr = store.Commit(); if (hr != 0) Marshal.ThrowExceptionForHR(hr);
      } finally { Marshal.FreeCoTaskMem(v.p); Marshal.ReleaseComObject(store); }
    }
  }
}
"@
}
[NagShortcut.AppId]::Set((Resolve-Path $Shortcut).Path, $AppId)
Write-Host "App ID set on $Shortcut"
