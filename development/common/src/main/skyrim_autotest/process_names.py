"""Process names used for Skyrim host and ownership checks."""

VR_NAMES = {'vrserver.exe', 'vrmonitor.exe', 'vrcompositor.exe', 'vrstartup.exe',
            'vrdashboard.exe', 'vrwebhelper.exe', 'vrprismhost.exe'}
VR_ACTIVE_NAMES = VR_NAMES | {'steamvr_room_setup.exe'}
GAME_NAMES = {'skyrimvr.exe', 'sksevr_loader.exe', 'skyrimse.exe', 'skse64_loader.exe'}
