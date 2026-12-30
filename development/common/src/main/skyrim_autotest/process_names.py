"""Process names used for Skyrim host and ownership checks."""

IMAGES = {
    'vrstartup.exe': ('bin/win64/vrstartup.exe', 'producer'),
    'vrserver.exe': ('bin/win64/vrserver.exe', 'producer'),
    'vrcompositor.exe': ('bin/win64/vrcompositor.exe', 'producer'),
    'vrmonitor.exe': ('bin/win64/vrmonitor.exe', 'producer'),
    'vrdashboard.exe': ('bin/win64/vrdashboard.exe', 'helper'),
    'vrprismhost.exe': ('bin/win64/vrprismhost.exe', 'helper'),
    'vrwebhelper.exe': ('bin/vrwebhelper/win64/vrwebhelper.exe', 'helper'),
    'steamvr_room_setup.exe': ('tools/steamvr_room_setup/win64/steamvr_room_setup.exe', 'startup-scene'),
}
VR_ACTIVE_NAMES = set(IMAGES)
VR_NAMES = VR_ACTIVE_NAMES - {'steamvr_room_setup.exe'}
GAME_NAMES = {'skyrimvr.exe', 'sksevr_loader.exe', 'skyrimse.exe', 'skse64_loader.exe'}
