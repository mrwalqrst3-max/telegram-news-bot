#!/usr/bin/env bash
# يحفظ ملف الحالة في المستودع حتى لا يُعاد نشر خبر مرتين بين التشغيلات.
set -euo pipefail

git config user.name "news-bot"
git config user.email "actions@users.noreply.github.com"

if [ -z "$(git status --porcelain state/)" ]; then
  echo "لا تغييرات في الحالة."
  exit 0
fi

git add state/state.json
git commit -m "chore(state): تحديث حالة النشر [skip ci]"

branch="${GITHUB_REF_NAME:-main}"
for attempt in 1 2 3; do
  if git pull --rebase --autostash origin "$branch" && git push origin "HEAD:$branch"; then
    echo "حُفظت الحالة في الفرع $branch."
    exit 0
  fi
  echo "محاولة $attempt لدفع الحالة لم تنجح، إعادة المحاولة..."
  sleep 4
done

echo "تعذر حفظ الحالة بعد ثلاث محاولات."
exit 1
