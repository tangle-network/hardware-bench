#!/usr/bin/env bash
# Proof that hwb-cap counts boxes: with a 2-box cap, a graph cell (--boxes 2) takes both slots, so nothing else runs
# beside it; two 1-box cells run together and a graph cell waits for both; more boxes than the pool refuses. Local
# sleep commands only, no Sandbox boxes. usage: tools/hwb-cap-boxes-proof.sh <out dir>
set -uo pipefail
out=$1; mkdir -p "$out"; cap=$(cd "$(dirname "$0")" && pwd)/hwb-cap.sh
cfg=$(mktemp); printf '2\nboxproof 2\n' > "$cfg"; export HWB_CAP_CONFIG=$cfg
t0=$(date +%s.%N)
job() { local name=$1 boxes=$2 secs=$3
  bash "$cap" run --pool boxproof --boxes "$boxes" --label "$name" -- bash -c "s=\$(date +%s.%N); sleep $secs; e=\$(date +%s.%N); echo $name $boxes \$s \$e >> '$out/intervals.txt'" 2>>"$out/hwb-cap.log"; }
: > "$out/intervals.txt"
# phase 1: graph cell first, then two 1-box cells; phase 2: two 1-box cells, then a graph cell
job graph-A 2 6 & sleep 1; job single-1 1 3 & job single-2 1 3 & wait
job single-3 1 6 & job single-4 1 6 & sleep 1; job graph-B 2 3 & wait
bash "$cap" run --pool boxproof --boxes 3 -- true 2>>"$out/hwb-cap.log"; echo "boxes 3 exit=$?" > "$out/refusal.txt"
rm -f "$cfg"
python3 -I - "$out" <<'PY'
import sys
out=sys.argv[1]
iv=[l.split() for l in open(f"{out}/intervals.txt")]
iv=[(n,int(b),float(s),float(e)) for n,b,s,e in iv]
ev=sorted([(s,b) for _,b,s,_ in iv]+[(e,-b) for _,b,_,e in iv], key=lambda x:(x[0],x[1]))
cur=peak=0
for _,d in ev: cur+=d; peak=max(peak,cur)
def ov(a,b): return a[2]<b[3] and b[2]<a[3]
g=[x for x in iv if x[1]==2]; o=[x for x in iv if x[1]==1]
beside=[(a[0],b[0]) for a in g for b in o if ov(a,b)]
s34=[x for x in o if x[0] in("single-3","single-4")]
print("intervals:", [(n,b,round(s-iv[0][2],1),round(e-iv[0][2],1)) for n,b,s,e in iv])
print("peak boxes:", peak, "| a cell beside a graph cell:", beside or "none", "| singles 3+4 together:", ov(*s34))
ref=open(f"{out}/refusal.txt").read().strip(); print(ref)
ok = peak<=2 and not beside and ov(*s34) and ref=="boxes 3 exit=78" and len(iv)==6
print("PASS" if ok else "FAIL"); sys.exit(0 if ok else 1)
PY
