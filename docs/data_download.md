# Downloading a day of raw data

Author: Yiqi (Yiqi Xu). Source: the professor's archive (campus VPN + Illinois login).
NASDAQ data is licensed: fine to share inside the team, never in this public repo or anywhere public (CLAUDE.md).

## Steps (Chrome)
1. `chrome://settings/downloads`: turn off "Ask where to save each file"; set the location to
   `FIN556/data/xnas/YYYYMMDD/` (new folder).
2. With the VPN on, open `https://vpn2.fintech.illinois.edu/db_raw_pcaps/xnas_pcaps/YYYYMMDD/` and log in.
3. Open the console (Cmd+Option+J), paste the script below with `D` set to the day, press Enter.
   - It prints the NASDAQ and IEX sizes, saves `YYYYMMDD_server_sizes.txt` (exact byte counts, for checking),
     and starts downloading 30 s later (`stopDownloads()` cancels).
   - Downloads are queued so that only about 4 run at once (all at once made some fail over the VPN).
     NASDAQ files first, the IEX DEEP file last.
   - Keep the tab open and don't change the download location until the console says everything has started.
     Failed files: "Resume" in `chrome://downloads`.
4. Move `data_feeds_YYYYMMDD_YYYYMMDD_IEXTP1_DEEP1.0.pcap.gz` to `FIN556/iexdownloaderparser/data/iex_downloads/DEEP/`.

```js
(async () => {
  const D = '20250407';                // trade date
  const SLOTS = 4, MBPS = 3;           // assume ~3 MB/s per download, at most ~4 at once
  const xbase = `/db_raw_pcaps/xnas_pcaps/${D}/`;
  const html = await (await fetch(xbase)).text();
  const doc = new DOMParser().parseFromString(html, 'text/html');
  const names = [...doc.querySelectorAll('a')].map(a => a.getAttribute('href')).filter(h => h && h.endsWith('.pcap.zst'));
  const iex = `data_feeds_${D}_${D}_IEXTP1_DEEP1.0.pcap.gz`;
  const files = names.map(n => ({ url: xbase + n, name: n }));
  files.push({ url: '/iex_raw_pcaps/' + iex, name: iex });       // NASDAQ first, IEX last
  for (let i = 0; i < files.length; i += 10) {
    await Promise.all(files.slice(i, i + 10).map(async f => {
      const h = await fetch(f.url, { method: 'HEAD' });
      f.size = h.ok ? Number(h.headers.get('content-length')) : -1;
    }));
  }
  const missing = files.filter(f => f.size < 0);
  const gb = b => (b / 1e9).toFixed(1) + ' GB';
  const xTotal = files.slice(0, -1).reduce((s, f) => s + f.size, 0);
  console.log(`NASDAQ: ${names.length} files, ${gb(xTotal)}; IEX: ${gb(files.at(-1).size)}; total ${gb(xTotal + files.at(-1).size)}`);
  if (missing.length) { console.warn('not on the server:', missing.map(f => f.name)); return; }
  const list = new Blob([files.map(f => `${f.name} ${f.size}`).join('\n') + '\n'], { type: 'text/plain' });
  const m = document.createElement('a'); m.href = URL.createObjectURL(list); m.download = `${D}_server_sizes.txt`;
  document.body.appendChild(m); m.click(); m.remove();
  const free = Array(SLOTS).fill(0); let t = 30;                 // start in 30 s; stopDownloads() cancels
  for (const f of files) {
    free.sort((a, b) => a - b);
    f.start = Math.max(t, free[0]);
    free[0] = f.start + f.size / (MBPS * 1e6);
    t = f.start + 2;
  }
  let n = 0;
  const timers = files.map(f => setTimeout(() => {
    const a = document.createElement('a'); a.href = f.url; a.download = ''; document.body.appendChild(a); a.click(); a.remove();
    n += 1;
    console.log(`[${n}/${files.length}] started ${f.name} (${gb(f.size)})` + (n === files.length ? '  -- all started' : ''));
  }, f.start * 1000));
  window.stopDownloads = () => { timers.forEach(clearTimeout); console.log('cancelled the downloads not yet started'); };
  console.log(`starting in 30 s; the last file (IEX) starts in about ${Math.round(files.at(-1).start / 60)} min. stopDownloads() cancels`);
})();
```

## After downloading
- Check sizes against `YYYYMMDD_server_sizes.txt` and decompress-test (`zstd -t`, `gzip -t`).
- Parse: `scripts/nasdaq_itch_extract.py --date YYYYMMDD` and `scripts/iex_deep_extract.py --date YYYYMMDD`
  (both can be run again to continue if cut short), then the analysis scripts.
- Disk: a calm day is ~20 GB (NASDAQ ~15 + IEX ~6), a tariff-week day can be 45-55 GB. Once parsed, the raw
  files can be freed (OneDrive "Free Up Space") or deleted; the archive keeps them.
