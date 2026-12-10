#!/usr/bin/env bash
# Publishes the current over-the-air update to older App Store builds too (mobile/store/older-runtimes.json).
# Run from mobile/ after `npm ci`, with EXPO_TOKEN and the EXPO_PUBLIC_* values set, and MESSAGE.
# DRY_RUN=1 only runs the safety checks.
set -euo pipefail
list=store/older-runtimes.json
count=$(node -p "require('./$list').runtimes.length")
for i in $(seq 0 $((count - 1))); do
  label=$(node -p "require('./$list').runtimes[$i].label")
  runtime=$(node -p "require('./$list').runtimes[$i].runtime")
  missing=$(node -p "require('./$list').runtimes[$i].missing_native.join(' ')")
  plist=$(node -p "(require('./$list').runtimes[$i].missing_info_plist||[]).join(' ')")
  echo "== $label (runtime $runtime), lacks: ${missing:-nothing} ${plist:+(Info.plist: $plist)}"

  # 1. Nothing imports a missing package directly (it would crash on that build); only guarded require() is allowed.
  for pkg in $missing; do
    if grep -rEl "from ['\"]([./]*modules/)?$pkg['\"/]|import ['\"]([./]*modules/)?$pkg['\"/]" src; then
      echo "::error::Files above import $pkg directly, which $label doesn't have. Load it through a guard like src/lib/clipboard.ts."
      exit 1
    fi
  done

  # 2. Main without those packages must have exactly that build's runtime, so no other native change is hiding.
  tmp=$(mktemp -d)
  cp -a . "$tmp/m"
  (
    cd "$tmp/m"
    for pkg in $missing; do
      if [ -d "modules/$pkg" ]; then
        rm -rf "modules/$pkg"  # our own native module (mobile/modules/)
      else
        node -e "const f='package.json',p=require('./'+f);delete p.dependencies[process.argv[1]];require('fs').writeFileSync(f,JSON.stringify(p,null,2))" "$pkg"
        rm -rf "node_modules/$pkg"
      fi
    done
    for key in $plist; do
      node -e "const f='app.json',c=require('./'+f);delete c.expo.ios.infoPlist[process.argv[1]];require('fs').writeFileSync(f,JSON.stringify(c,null,2))" "$key"
    done
    got=$(npx expo-updates fingerprint:generate --platform ios | node -e 'let s="";process.stdin.on("data",d=>s+=d).on("end",()=>console.log(JSON.parse(s).hash))')
    echo "main without those packages: $got"
    if [ "$got" != "$runtime" ]; then
      echo "::error::Main has another native change that $label lacks, so this update would crash there. Skipping all older builds. Raise MIN_BUILD in api/app_version.py so those owners update from the App Store, and drop the entry."
      exit 1
    fi
  )
  rm -rf "$tmp"

  [ "${DRY_RUN:-}" = "1" ] && continue
  # 3. Publish the same JavaScript under that build's runtime.
  cp app.json "$RUNNER_TEMP/app.json.bak"
  node -e "const f='app.json',c=require('./'+f);c.expo.runtimeVersion=process.argv[1];require('fs').writeFileSync(f,JSON.stringify(c,null,2))" "$runtime"
  npx -y eas-cli@latest update --channel production --environment production --platform ios --message "$MESSAGE (for $label)" --non-interactive
  cp "$RUNNER_TEMP/app.json.bak" app.json
done
