"""Android 设备上的打地鼠：通过 scrcpy 看到屏幕，用 YOLO 模型找到地鼠，点击
每一只直到把它打掉，并记录每个类型用了多少次点击。

    config      可调参数和洞的位置（数据目录中的 JSON）
    tracker     每个洞一个状态机：出现 / 被击 / 消失，类型按投票，打掉或逃脱
    scheduler   下一次点击给哪只地鼠（间隔、轮流）
    calibrate   根据地鼠出现的位置确定洞的位置
    store       SQLite（sessions、mole_events、clicks）由自己的线程写入，外加关键帧
    render      画有洞和检测结果的预览
    engine      把它们串起来的线程，以及 API 调用的内容
"""
