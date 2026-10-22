FROM --platform=linux/amd64 python:3.13-bookworm
RUN apt-get update -qq && apt-get install -y -qq --no-install-recommends dbus libgl1 libegl1 libfontconfig1 libglib2.0-0 libxkbcommon0 libxkbcommon-x11-0 libdbus-1-3 libxcb-cursor0 >/dev/null && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir PySide6-Essentials==6.12.0 jeepney==0.9.0 dbus-next==0.2.3 hatchling platformdirs keyring httpx websocket-client
WORKDIR /work
ENV QT_QPA_PLATFORM=offscreen XDG_SESSION_TYPE=wayland XDG_CURRENT_DESKTOP=KDE
CMD ["sh", "-c", "pip install --no-deps --no-build-isolation -e /work && exec dbus-run-session -- python /work/scripts/linux-dbus-harness/driver.py"]
