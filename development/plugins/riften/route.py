"""Generate a fresh-session Riften camera benchmark for Autotest."""
import json
import math

def scenario(survival=None,edition="se"):
    steps = []
    def add(name, tool, checks=None, **args):
        step = dict(name=name, tool=tool, args=args, timeout=20)
        if checks:
            step["assert"] = [dict(path=k, equals=v) for k,v in checks.items()]
        else:
            step["observe"] = True
        steps.append(step)

    add("Scene", "inspect", {"playerLoaded":True}, kind="scene")
    add("Load order", "inspect", kind="mods")
    add("Travel to Riften","console",command="coc RiftenOrigin")
    add("Arrival","wait",ms=9000)
    if survival:
        add("Verify survival prompt","menu",survival,action="describe")
        add("Decline survival","menu",action="accept",index=1)
        add("Resume","wait",ms=1500)
    add("North gate","console",command="player.moveto 00064AE0")
    add("Settle","wait",ms=2000)
    add("Noon", "console", command="set gamehour to 12")
    add("Clear weather", "console", command="fw 10E1F2")
    add("Enable camera", "camera", action="freecam", on=True)
    add("Place camera", "camera", action="drive", x=174305,y=-92649,z=11264,
        yaw=math.radians(181),pitch=0)
    add("Warm up", "wait", ms=5000)
    add("Check camera", "camera", {"freeCamOwned":True}, action="get")
    add("Environment", "inspect", {"worldspace.formId":"0x00016BB4","weather.formId":"0x0010E1F2"},kind="scene")
    add("Sample", "probe", action="start", names=["autotest.riften.elapsedMs"],frames=36000)
    add("Reset draws", "inspect", kind="draws",reset=True)
    add("Begin route", "autotest_riften_run", {"armed":True})
    for i in range(3):
        add("Travel "+str(i+1), "wait", ms=10000)
    add("Draws", "inspect", kind="draws")
    add("Stop", "probe",action="stop",recordingId=1)
    add("Destination", "camera", {"freeCamOwned":True},action="get")
    add("Restore camera", "camera",action="freecam",on=False)
    add("Route status", "test-extension", {"result.available":True,"result.routeState":"done"},extension="autotest.riften",
        version="0.1.0", operation="sample",request={})
    add("Timeline", "probe",action="read",format="csv",recordingId=1)
    if edition=="vr":
        add("Frame clock", "autotest_riften_timeline", {"complete":True})
    plan = dict(schemaVersion=1,requireSaveCustody=True,cell="QASmoke",steps=steps)
    if edition=="vr":
        plan.update(startMode="new-game",cell="RealmLorkhan")
    return plan

if __name__=="__main__":
    import argparse
    from pathlib import Path
    parser=argparse.ArgumentParser()
    parser.add_argument("--edition",choices=["se","vr"],default="se")
    parser.add_argument("--decline-survival",type=Path,help="Exact localized menu describe JSON with No as the second choice")
    args=parser.parse_args()
    match=None
    if args.decline_survival:
        prompt=json.loads(args.decline_survival.read_bytes())
        yes,no=prompt["buttons"]
        if not prompt["bodyText"] or not yes or not no or yes==no:
            parser.error("Invalid prompt")
        match={"bodyText":prompt["bodyText"],"buttons.0":yes,"buttons.1":no}
    print(json.dumps(scenario(match,args.edition),indent=2))

