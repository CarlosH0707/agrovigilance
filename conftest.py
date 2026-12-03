import os
import time

# Fuso exótico (UTC+14, só Unix: tzset): código que use o fuso local em vez do do talhão ou de UTC quebra a suíte.
os.environ["TZ"] = "Pacific/Kiritimati"
time.tzset()
if time.timezone != -14 * 3600:
    raise RuntimeError("TZ do conftest não aplicado (falta tzdata?)")
