"""Whack-a-mole on an Android device: see the screen through scrcpy, find moles with the YOLO model, tap
each one until it is knocked out, and record how many taps each type took.

    config      the tunables and the hole positions (JSON in the data directory)
    tracker     a state machine per hole: appear / hit / vanish, the type by vote, killed or escaped
    scheduler   which mole gets the next tap (intervals, round robin)
    calibrate   hole positions from where moles showed up
    store       SQLite (sessions, mole_events, clicks) written by its own thread, plus keyframes
    render      the preview with holes and detections drawn on
    engine      the threads that tie it together, and what the API calls
"""
