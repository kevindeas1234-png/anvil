# SECURITY POSTURE — node-0001

Written 2026-12-23, after a deliberate audit rather than in hope. Every line here
is something you can check with a command, and the "not protected" section is the
point of the document.

## What is exposed, and to whom

```
ss -tlnp        on the node, at any time
```

| Port | Bound to | Reachable from |
|---|---|---|
| 22 sshd | 0.0.0.0 | **the house LAN only** (firewall), key only (sshd) |
| 8090 anvil-web | 0.0.0.0 | **the house LAN only** (firewall), token + HTTPS |
| 8080 llama-server | 127.0.0.1 | the node itself; we reach it through an SSH tunnel |
| 631 cupsd | 127.0.0.1 | nothing of consequence; printing on a headless box is dead weight |

## What is enforced

- **Firewall: inbound default deny.** `nft list ruleset` shows one table, `anvil`,
  dropping everything except established conversations, loopback, ICMP, and TCP 22
  and 8090 from `192.168.0.0/24`. Loaded at boot by `nftables.service`.
- **SSH: keys only.** `sshd -T | grep passwordauthentication` → `no`. MaxAuthTries
  3, AllowUsers root kevin, root restricted to keys.
- **The model is not on the network.** Loopback only; the console reaches it over
  the SSH tunnel, and the phone console talks to the node, not to the model.
- **The web console needs a token**, generated once, root-only, compared in
  constant time, over HTTPS with a self-signed certificate. Five fixed actions,
  no shell. Every request logged with the remote address.
- **Security updates install themselves.** `unattended-upgrades` active, origins
  limited to Debian and Debian-Security.
- **Everything is recorded, below the software.** Immutable kernel audit of every
  exec, hash-chained copies pulled to another machine every 30 minutes. An
  intruder has to defeat a machine they are not on to erase the record.
- **The agent cannot exceed its fence.** `capabilities.json`: no sudo, no disk
  writes, no reboot, no flashing images, no unattended metal boot — and every use
  and refusal logged.

## What is NOT protected — read this part twice

1. **The router.** **UPnP is off** (confirmed 2026-12-23), which removes the way a
   device on the LAN - or malware on one - can open a port by asking the router.
   Worth checking the router's *port forwarding* list once, by eye, for anything
   added by hand.

   Even so, the firewall is the real barrier and it does not depend on the router:
   ports 22 and 8090 accept connections whose source address is in
   `192.168.0.0/24` **only**. Traffic arriving through a forwarded port carries an
   internet source address, so it is dropped before sshd or the web console ever
   see it. Forwarding the ports would not expose them; it would only produce
   dropped packets and a red case light.
2. **Physical access.** Anyone who can plug in a stick can boot ANVIL, or any
   Linux, and read the disks. A BIOS password would help; it also fights the
   USB-boot testing this project depends on. Not set, deliberately, and worth
   revisiting.
3. **The token is a key.** It is in the URL you first used, so it is in that
   browser's history. Rotate it by deleting `/etc/anvil/web.token` and restarting
   `anvil-web`. Anyone on the WiFi holding it can ask the model and answer
   capability requests.
4. **Your Windows PC.** It holds the SSH keys, the model, and the audit archive. A
   compromised PC owns all three. Keep it patched; the LM Studio token should be
   rotated (the earlier transcript mentioned a key pasted into a chat).
5. **Nothing shouts yet.** The audit trail records an intrusion, and the firewall
   counts dropped packets, but no service reads those counters and raises an
   alarm. Detection is manual today.
6. **The model itself.** It can read allow-listed web pages and be told to do
   things by them; that is why fetched text is labelled as data and the domain
   list is short. It cannot write outside its workspace, and it cannot widen its
   own capabilities.

## The uncomfortable truth about "hacker swarms"

Home networks are rarely breached by cleverness. They are breached by a service
left open, a password that was guessed, or software that was not updated. This
document closes those three, in that order, and says plainly where the remaining
risk lives: at the router, and at the PC on the other end of the SSH key.

## Checks worth running occasionally

```sh
ss -tlnp                                   # what is listening, and to whom
nft list ruleset                           # what the firewall is enforcing
sshd -T | grep -E 'password|permitroot'    # how anyone can get in
journalctl -u ssh | grep -c 'Failed pass'  # attempts against the door
anvil-requests list                        # what the agent has asked for
cat /srv/anvil-data/web/access.log | tail  # who has used the phone console
```
