# Share your GPU (host mode)

A computer with a strong GPU can transcribe for your other devices: the Viska Voice keyboard on
your phone, or Viska on another computer. Everything stays on your own tailnet.

1. Open **Settings > Host mode – share GPU** and switch on **Share this computer's GPU**.
2. Pick the models for Swedish and English (the suggestion fits your GPU; download what is
   missing). **Change models…** reopens the picker later.
3. Click **Publish via Tailscale** (public HTTPS port 8443 by default; Tailscale only allows 443,
   8443 and 10000). Viska runs `tailscale serve` for you and shows the address,
   for example `https://my-pc.tailnet.ts.net:8443`. If Tailscale asks for a one-time permission,
   run the shown `sudo tailscale set --operator=$USER` once.
4. Pair a device: on the phone, open Viska Voice and scan the code from **Show pairing code**.
   On another computer, choose the engine **Remote GPU (Viska host)** and paste the link from
   **Copy pairing link** into the host address field: address and token are filled in.
5. Optional: **Run as a background service** keeps the host running without the Viska window.

The token stays in the system keyring; renew it with **Renew** if a device is lost (paired
devices must then be paired again). Protocol: [HOST_PROTOCOL.md](HOST_PROTOCOL.md).
