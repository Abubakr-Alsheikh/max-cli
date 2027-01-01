# Serve: Max in Your Browser

`max serve` opens Max's video, audio, image and PDF tools as a page in your browser. Drop files in, pick what to do, set the options and download the results.

```bash
max serve                       # opens the page
max serve --no-open             # only prints the link
max serve --lan                 # for your phone: shows a QR code
max serve --port 9000           # a port you choose
max serve --max-upload 500MB    # refuse files above this size
```

Press Ctrl+C in the terminal to stop it.

**Options:**

- `--port`, `-p` - Port to use (default: 8710, or a free one when another program has it)
- `--no-open` - Print the link without opening the browser
- `--lan` - Let your phone in, over your home network
- `--address` - This computer's address to use on the network, when Max picks the wrong one. Turns on `--lan`
- `--max-upload` - Largest file the page takes (default: `4GB`)
- `--cert`, `--key` - Use HTTPS, with your own certificate (see [HTTPS](#https))
- `--name` - The name in the certificate, when it isn't the computer's address

## What it can do

| Files | Actions |
|-------|---------|
| Video | compress, convert, to-audio, gif, cut, cut-silence, snap, louder, mute, brightness, color, stabilize, normalize, denoise |
| Audio | compress, audio-convert, cut, cut-silence, louder, normalize, denoise, and get, which shows the tags |
| Images | compress, resize, convert, strip |
| PDFs | merge, compress, bundle, split, ocr, stamp, lock, rip, form data, form fill, form flatten, optimize, compare |

The options are those of [`max video`](media.md), [`max audio`](audio.md), [`max images`](images.md) and [`max pdf`](pdf.md). With several files, most actions run once per file, and you can download the results one by one or as a ZIP. Merge and bundle join the files in the order of the list; the arrow moves a file up. Compare needs exactly two PDFs.

The page doesn't take SVG or TGA files. Use `max images` for those. Joining videos, transcripts, editing tags and organizing music stay in the terminal and the dashboard: they read or change files on this computer, or spend your Gemini key.

Video and audio need FFmpeg on the computer (`max config setup-ffmpeg`), and OCR needs [Tesseract](pdf.md).

### Long jobs

Video, audio and OCR run one at a time, below normal priority, so the computer stays usable. The page says how many jobs are ahead of yours, then shows the percentage done. A few kinds of work can't tell, so there you see only the time. Photos and other PDFs don't wait behind them.

An upload that loses the connection goes on where it stopped once the phone is back, as long as the page stays open. After a reload, add the file again.

You can lock your phone while the computer works. Open the page again and it shows where the job is; so does a reload in the same tab. **Stop** ends the work at once. So does stopping Max, so leave it running until the job ends.

Videos and sound play on the page when your browser knows the format. MP4 and MP3 play everywhere.

## On your phone

1. Connect the phone to the same Wi-Fi as the computer.
2. Run `max serve --lan` on the computer.
3. Scan the QR code with the phone's camera and open the link.

The terminal prints `Connected:` with the phone's address. For another phone, or this computer's own browser, press Enter to get a new code.

To save a picture to your photos, tap its small preview, then hold your finger on the picture. **Download** saves it with your files.

**Use it on a network you trust.** The phone and the computer talk over plain HTTP, so someone else on the same Wi-Fi could read the files you send and take over your session. At home that's you and your family. Don't use it in a café or a hotel, or turn on [HTTPS](#https).

### HTTPS

With a certificate, nobody on the network can read the files or take over your session. Max doesn't make one: a phone shows a full-page warning for a certificate it doesn't know. Two tools give you one it trusts.

**Tailscale** puts your devices on a private network of their own, and works away from home too. Turn on HTTPS certificates in its admin console, then use your computer's name and address from `tailscale status`:

```bash
tailscale cert laptop.example.ts.net
max serve --address 100.101.102.103 --name laptop.example.ts.net --cert laptop.example.ts.net.crt --key laptop.example.ts.net.key
```

**[mkcert](https://github.com/FiloSottile/mkcert)** makes one for your home network. You install its root certificate on the phone once; its README says how. Keep the root's key on your computer: whoever has it can pose as any website to that phone.

```bash
mkcert -install
mkcert 192.168.1.20
max serve --address 192.168.1.20 --cert 192.168.1.20.pem --key 192.168.1.20-key.pem
```

Both files must be in PEM format, and the key can't have a password.

### The phone can't open the page

**Windows' firewall blocks it.** The first time, Windows may ask whether Python can use the network: allow it. If it never asked, or you said no:

1. Open **Settings** > **Network & internet**, choose your Wi-Fi, and set it to **Private network**. Windows blocks more on a public one.
2. Open **Windows Security** > **Firewall & network protection** > **Allow an app through firewall** > **Change settings**. Tick **Private** for each **Python** in the list. If none is there, use **Allow another app** and pick the `python.exe` that `max doctor` shows.

Or do both in PowerShell, opened as administrator. The rule lets only devices on your own network in, and only to Max's usual port:

```powershell
Set-NetConnectionProfile -InterfaceAlias "Wi-Fi" -NetworkCategory Private
New-NetFirewallRule -DisplayName "Max serve" -Direction Inbound -Action Allow -Protocol TCP -LocalPort 8710 -Profile Private -RemoteAddress LocalSubnet
```

`Remove-NetFirewallRule -DisplayName "Max serve"` takes the rule away again.

**A VPN on the computer or the phone.** Many VPNs block the local network. Turn on "allow LAN connections" in the VPN's settings, or pause it.

**The wrong address.** With several networks, Max may pick one the phone isn't on. `max serve --address 192.168.1.20` sets it.

**A guest network.** Guest Wi-Fi often keeps devices apart. Use the main one.

## Who can use it

Without `--lan`, only this computer: the page isn't on your network.

The link in the terminal holds a code that works once, within 10 minutes. The browser that opens it stays in for 12 hours, or until you stop Max. For another browser, press Enter in the terminal to get a new link. Other websites open in your browser can't use the page.

## Where the files go

Max copies each file you add to `~/.max_cli/web/` and works on the copy. Your own files don't change, and nothing leaves your computer.

**Start over** deletes the copies and results. Stopping Max with Ctrl+C deletes everything, so download what you want to keep first. If you close the terminal window instead, the next `max serve` deletes what's left once it's a day old.
