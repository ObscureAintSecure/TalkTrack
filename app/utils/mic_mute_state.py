"""Detect Windows microphone mute state via IAudioEndpointVolume.

Enumerates active capture endpoints, reads each one's mute flag, and
matches against the sounddevice mic name (which may be truncated to 31
characters by the MME driver).  No Qt here — called from a QTimer in
MainWindow.
"""

import logging

from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

logger = logging.getLogger(__name__)

_SOUNDDEVICE_NAME_LIMIT = 31


def _names_match(endpoint_name, sd_name):
    """True if the Windows endpoint name matches the sounddevice name.

    sounddevice truncates device names to 31 characters (MME limit), so
    "Microphone (Realtek High Definition Audio)" becomes
    "Microphone (Realtek High Defini". We match if the full endpoint name
    starts with the truncated sounddevice name, or they are equal.
    """
    if not endpoint_name or not sd_name:
        return False
    ep = endpoint_name.lower()
    sd = sd_name.lower()
    if ep == sd:
        return True
    if len(sd) >= _SOUNDDEVICE_NAME_LIMIT and ep.startswith(sd):
        return True
    if len(ep) >= _SOUNDDEVICE_NAME_LIMIT and sd.startswith(ep):
        return True
    return False


def get_capture_mute_states():
    """Return [(friendly_name, is_muted)] for all active capture endpoints.

    Returns [] on any COM error (non-Windows, COM not initialized, etc.).
    """
    try:
        import comtypes
        from ctypes import POINTER, cast, pointer
        from pycaw.api.mmdeviceapi import PROPERTYKEY

        pk = PROPERTYKEY()
        pk.fmtid = comtypes.GUID("{a45c254e-df1c-4efd-8020-67d146a850e0}")
        pk.pid = 14

        enumerator = AudioUtilities.GetDeviceEnumerator()
        collection = enumerator.EnumAudioEndpoints(1, 1)
        count = collection.GetCount()

        results = []
        for i in range(count):
            try:
                dev = collection.Item(i)
                store = dev.OpenPropertyStore(0)
                pv = store.GetValue(pointer(pk))
                name = pv.GetValue()

                interface = dev.Activate(
                    IAudioEndpointVolume._iid_, comtypes.CLSCTX_ALL, None
                )
                volume = cast(interface, POINTER(IAudioEndpointVolume))
                muted = bool(volume.GetMute())
                results.append((name, muted))
            except Exception:
                continue
        return results
    except Exception:
        return []


def is_mic_muted(mic_name):
    """Check if the Windows mic matching mic_name is muted.

    mic_name: device name as reported by sounddevice (may be truncated).
    Returns True if muted, False if not, None if device not found.
    """
    states = get_capture_mute_states()
    for endpoint_name, muted in states:
        if _names_match(endpoint_name, mic_name):
            return muted
    return None


def effective_mute(manual, follow, windows):
    """Compute the effective mute state.

    manual: user pressed the mute button in TalkTrack
    follow: audio.follow_windows_mic_mute setting is on
    windows: Windows reports the mic as muted
    """
    return manual or (follow and windows)
