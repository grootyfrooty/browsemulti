"""BrowseMulti: start here.

    python main.py            opens the window
    BrowseMulti.exe       the same, for the installed program

Two extra modes are used behind the scenes:
    --run-profile NAME --url URL    opens one profile's browser (started by the window)
    --self-test                     checks that opening and closing a browser works
    --license-status                writes the plan and machine code to license_status.txt
"""
import os
import sys
import time


def self_test():
    import profile_core as core

    name = "_selftest"
    result = "FAIL"
    try:
        if name in core.load_db():
            core.delete_profile(name)
        core.create_profile(name, None, "self test", enforce=False)
        core.launch_profile(name, "about:blank")
        for _ in range(80):
            if core.profile_running(name):
                break
            time.sleep(0.25)
        time.sleep(2.5)  # the browser should still be open after a moment
        was_running = core.profile_running(name)
        core.stop_profile(name)
        time.sleep(0.5)
        was_stopped = not core.profile_running(name)
        core.delete_profile(name)
        result = "PASS" if was_running and was_stopped else f"FAIL (open: {was_running}, closed again: {was_stopped})"
    except Exception as error:
        result = f"FAIL ({error})"
    with open(os.path.join(core.BASE, "selftest.log"), "w") as f:
        f.write(result + "\n")
    print("self-test:", result)


def license_status():
    import profile_core as core
    import licensing

    text = core.license_summary() + "\nMachine code: " + licensing.machine_code()
    with open(os.path.join(core.BASE, "license_status.txt"), "w") as f:
        f.write(text + "\n")
    print(text)


def main():
    args = sys.argv[1:]
    if args and args[0] == "--run-profile":
        import profile_core as core

        name = args[1]
        url = args[args.index("--url") + 1] if "--url" in args else core.DEFAULT_URL
        core.run_profile(name, url)
    elif args and args[0] == "--self-test":
        self_test()
    elif args and args[0] == "--license-status":
        license_status()
    else:
        import profile_gui

        profile_gui.main()


if __name__ == "__main__":
    main()
