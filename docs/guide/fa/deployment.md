# وقت · راه‌اندازی

[معرفی](index.md) · [امکانات](features.md) · [دستیار و عامل‌ها](agents.md) · [رابط‌ها](interfaces.md) · **راه‌اندازی** · [English](../en/deployment.md)

[داکر کامپوز](deployment.md#deploy-docker) · [کوبرنتیز و هلم](deployment.md#deploy-kubernetes) · [انسیبل](deployment.md#deploy-ansible) · [اوپن‌توفو و ترافورم](deployment.md#deploy-infrastructure) · [وگرنت](deployment.md#deploy-vagrant) · [گیت‌آپس با فلاکس](deployment.md#deploy-flux)

<a id="deploy-docker"></a>

## داکر و محیط توسعه

<p align="center"><img src="../figures/docker.svg" alt="داکر کامپوز" width="496"></p>

از ریشهٔ مخزن همان محصول شروع کنید. داکر، کامپوز نسخهٔ دو و میک در دسترس باشند. پوشه‌ای با پایگاه دادهٔ آزمایشی جدا انتخاب کنید. پیش از اتصال چند محصول، پورت‌های مشترک را جابه‌جا کنید و نشانی بازگشت ورود را با پورت تازه یکسان بگذارید.

فرمان راه‌اندازی فایل .env.dev را آماده می‌کند و دو فایل کامپوز محصول و هسته را با هم می‌خواند. درگاه هسته را آزاد بگذارید. برای میزبان و مهمان دو نمایهٔ مرورگر و برای تقویم بیرونی فقط حساب مجاز به‌کار ببرید.

**پورت‌های میزبان** `2525`, `3500`, `8025`, `8080`, `9500`, `55432`

```bash
set -eu
test -f .env.dev || cp .env.dev.example .env.dev
make dev
```

در مرورگر [http://localhost:3500](http://localhost:3500) را باز کنید. پس از بالا آمدن سرویس‌ها، در پایانهٔ دیگری وضعیت و لاگ‌ها را ببینید.

```bash
docker compose -f compose.yaml -f compose.core.yaml config --services
docker compose -f compose.yaml -f compose.core.yaml ps
docker compose -f compose.yaml -f compose.core.yaml logs --tail=60 web api sync scheduler
```

### یک مسیر را کامل کنید

برای مرور نمونه‌کار ۳۰ دقیقه وقت و ده دقیقه فاصله بگذارید. منطقهٔ زمانی را از دید مهمان ببینید، یک وقت بگیرید و پس از جابه‌جایی آزاد شدن زمان قبلی را بررسی کنید.

لینک جلسه به سرویس انتخابی وابسته است. اگر مجوز تقویم لغو شده، حساب میزبان را دوباره متصل کنید و تداخل‌ها را بسنجید. پیش از دعوت، لینک مهمان را بررسی کنید.

همگام‌سازی تقویم را جدا از رزروهای ثبت‌شده بسنجید. پیش از تکرار درخواست جلسه، رزرو و رویداد تقویم را ببینید. تأخیر پیوند ویدئو نباید رزرو دوم بسازد.

برای توقف بدون حذف داده‌ها این دستور را از همان پروژه اجرا کنید.

```bash
docker compose -f compose.yaml -f compose.core.yaml stop
```

## اتصال به هسته

در هسته، شناسهٔ صادرکننده، آدرس عمومی و نشانی بازگشت برنامه را بررسی کنید. مرورگر باید به آدرس عمومی برسد و سرویس باید به نشانی داخلی درست وصل شود. مجوز ورود کاربر و دسترسی سرویس را جداگانه آزمایش کنید. کلیدهای سرور را در مخزن، فایل خروجی راهنما یا بستهٔ مرورگر نگذارید.

زمان‌بندی را به وقت، ساختار مصاحبه را به صحبت و ارزیابی را به توان بسپارید. راهنمای مصاحبه در هسته اطلاعات هر سرویس متصل را جدا نشان می‌دهد.

<a id="deploy-kubernetes"></a>

## کوبرنتیز و هلم

<p align="center"><img src="../figures/kubernetes.svg" alt="کوبرنتیز و هلم" width="496"></p>

[Chart.yaml](../../../deploy/helm/vaght/Chart.yaml) · [values.yaml](../../../deploy/helm/vaght/values.yaml) · [release.yml](../../../deploy/ansible/release.yml)

پیش از نصب، چارت را با مقادیر پیش‌فرض یا نمونهٔ آزمایشی مخزن رندر کنید. خروجی را مثل فایل خصوصی نگه دارید. این مرحله تنها پیش‌نمایش می‌سازد.

```bash
set -eu
umask 077
chart=deploy/helm/vaght
helm dependency build "$chart" --skip-refresh
helm lint "$chart"
preview=$(mktemp)
helm template vaght "$chart" --namespace resana > "$preview"
grep '^kind:' "$preview" | sort | uniq -c
printf 'Review %s locally\n' "$preview"
```

فایل پیش‌نمایش را در همان پایانه بررسی و پس از کار با `rm -- "$preview"` حذف کنید. برای محیط واقعی، مقادیر بازبینی‌شده را به جای تنظیمات آزمایشی بگذارید.

### اجزای این محصول

| کلید تنظیم | فعال | نمونه | پردازنده | حافظه | مقیاس خودکار |
| --- | --- | --- | --- | --- | --- |
| `components.web` | بله | 3 | 150m | 192Mi | HPA 3–16 |
| `components.api` | بله | 3 | 250m | 256Mi | HPA 3–20 |
| `components.relay` | بله | 1 | 50m | 160Mi | خاموش |
| `components.consumer` | بله | 1 | 100m | 192Mi | KEDA 1–4 |
| `components.sync` | بله | 2 | 100m | 192Mi | KEDA 2–8 |

بازهٔ مقیاس‌دهی حداقل و حداکثر تعداد نمونهٔ تنظیم‌شده را نشان می‌دهد. برای HPA منبع سنجه و برای KEDA اپراتور و منبع رخداد را بررسی کنید. در محاسبهٔ اولیه فقط اجزای فعال را در نظر بگیرید.

اعداد، درخواست هر نمونه در فایل تنظیمات هستند. خط تیره یعنی مقدار در این بخش مشخص نشده است. برای ظرفیت اولیه، تعداد نمونه‌های فعال را در درخواست هر نمونه ضرب کنید. ظرفیت پایگاه داده، سرویس‌های مشترک، کارهای ارتقا و زمان هم‌پوشانی نسخه‌ها را جداگانه در نظر بگیرید.

### محاسبهٔ منابع برنامه

| سناریو | پاد | پردازنده (میلی‌هسته) | حافظه (میبی‌بایت) |
| --- | --- | --- | --- |
| یک پاد برای هر جزء فعال | 5 | 650 | 992 |
| حداقل چارت | 10 | 1550 | 2080 |
| حداکثر چارت | 49 | 8650 | 10656 |

در [راهنمای تعاملی](../../explore.html?lang=fa#kubernetes)، بخش «برآورد منابع برنامه‌ها» را باز کنید. سناریوی مناسب را انتخاب کنید و خروجی JSON را با تنظیمات محیط خود بسنجید. حداقل و حداکثر برای اجزای ثابت برابر با تعداد نمونه‌های تعریف‌شده است.

**بخش‌های فایل تنظیمات** `image`, `host`, `gateway`, `cronJobs`, `migrations`, `config`, `secrets`, `postgres`, `networkPolicy`

### آماده‌سازی محیط

۱. مرجع تصویر هر جزء و نسخهٔ مناسب پایگاه داده را ثبت کنید. نتیجهٔ بازیابی پشتیبان را پیش از مهاجرت بررسی کنید.
۲. فضای نام، گواهی، نام میزبان، دسترسی به مخزن تصویر و ارجاع به کلیدهای سرور را با تنظیمات تطبیق دهید.
۳. نام محیط را در `CONTEXT`، فضای نام موجود را در `NAMESPACE` و مسیر مطلق فایل تنظیمات را در `VALUES` قرار دهید. این فایل را وارد گیت نکنید.

```bash
test -n "$CONTEXT" && test -n "$NAMESPACE" && test -f "$VALUES" || exit 1
kubectl --context "$CONTEXT" get namespace "$NAMESPACE"
helm lint deploy/helm/vaght -f "$VALUES"
```

### مسیر اول، نصب با هلم

این فرمان محیط انتخاب‌شده را تغییر می‌دهد. فقط پس از بازبینی خروجی و تعیین راه بازگشت اجرا کنید.

```bash
set -eu
chart=deploy/helm/vaght
helm dependency build "$chart" --skip-refresh
test -n "$CONTEXT" && test -n "$NAMESPACE" && test -f "$VALUES" || exit 1
helm lint "$chart" -f "$VALUES"
helm upgrade --install vaght "$chart" \
  --kube-context "$CONTEXT" --namespace "$NAMESPACE" \
  -f "$VALUES" --atomic --wait --timeout 15m
```

<a id="deploy-ansible"></a>

## مسیر دوم، انتشار با انسیبل

<p align="center"><img src="../figures/ansible.svg" alt="انسیبل" width="496"></p>

در این روش انسیبل همان چارت را نصب می‌کند. از پایتون ۳.۱۳ و یک محیط مجازی تازه استفاده کنید. در حالت بررسی، پلی‌بوک چارت را موقتاً کپی می‌کند، وابستگی‌های محلی را آماده می‌کند و خروجی را می‌سنجد.

```bash
python3.13 -m venv .release-venv
. .release-venv/bin/activate
python -m pip install ansible==13.8.0
ansible-galaxy collection list kubernetes.core
helm version --short
ansible-playbook -i localhost, deploy/ansible/release.yml --check
```

یک بار دیگر با فایل تنظیمات محیط بررسی کنید. پیش از نصب نتیجه را با نسخهٔ فعلی بسنجید.

```bash
ansible-playbook -i localhost, deploy/ansible/release.yml --check \
  -e resana_values="$VALUES"
```

مرحلهٔ بعدی با `resana_apply=true` نصب واقعی انجام می‌دهد. برای همان انتشار، روش اول را دوباره اجرا نکنید.

```bash
test -n "$CONTEXT" && test -n "$NAMESPACE" && test -f "$VALUES" && \
ansible-playbook -i localhost, deploy/ansible/release.yml \
  -e resana_context="$CONTEXT" \
  -e resana_namespace="$NAMESPACE" \
  -e resana_values="$VALUES" -e resana_apply=true
```

<a id="deploy-infrastructure"></a>

## مسیر سوم، اوپن‌توفو یا ترافورم

<p align="center"><img src="../figures/infrastructure.svg" alt="اوپن‌توفو و ترافورم" width="496"></p>

[آزمایش تعاملی](../../explore.html?lang=fa#infrastructure) · [برنامهٔ پیش‌نمایش](../../../deploy/cloud/preview/main.tf) · [برنامهٔ انتشار](../../../deploy/cloud/release/main.tf)

با پایتون ۳٫۱۰ یا جدیدتر، هلم ۳ و نسخهٔ ۱٫۱۰ یا بالاتر از شاخهٔ یکِ ابزار انتخابی شروع کنید. بررسی از ریشهٔ مخزن، چارت را در پوشه‌ای موقت می‌سازد. پیش‌نمایش هر ابزار با خروجی هلم به تفکیک نوع منبع مقایسه می‌شود. نسخهٔ کوبرنتیز را مطابق مقصد تنظیم کنید. آزمون‌های داخلی هلم در شمارش نیستند. برای بار اول به مخزن افزونه یا آینهٔ تأییدشده دسترسی داشته باشید.

**اجزای فعال پیش‌فرض** `web`, `api`, `relay`, `consumer`, `sync`

```bash
python3 deploy/cloud/run.py preview tofu --kube-version 1.35.0
python3 deploy/cloud/run.py preview terraform --kube-version 1.35.0
```

### مقایسهٔ نتیجه با راهنما

نسخهٔ `1.35.0` کوبرنتیز با مقادیر نمونه برای چارت `vaght` در مجموع 54 منبع می‌سازد. هر ابزار باید همین تعداد از هر نوع را در خروجی JSON نشان دهد. فقط همان خط خروجی را در بخش مقایسهٔ راهنمای تعاملی وارد کنید. مقادیر سفارشی می‌توانند این تعداد را تغییر دهند. یکسان بودن تعداد، آمادگی اجرا را تضمین نمی‌کند.

[مقایسه با اوپن‌توفو](../../explore.html?lang=fa&engine=tofu#infrastructure) · [مقایسه با ترافورم](../../explore.html?lang=fa&engine=terraform#infrastructure)

| نوع منبع | تعداد |
| --- | --- |
| `Cluster` | 1 |
| `ConfigMap` | 2 |
| `CronJob` | 12 |
| `Deployment` | 5 |
| `ExternalSecret` | 2 |
| `HTTPRoute` | 1 |
| `HorizontalPodAutoscaler` | 2 |
| `Job` | 1 |
| `NetworkPolicy` | 7 |
| `PodDisruptionBudget` | 5 |
| `Pooler` | 1 |
| `PrometheusRule` | 1 |
| `PrometheusServiceLevel` | 5 |
| `ScaledObject` | 2 |
| `ScheduledBackup` | 1 |
| `Service` | 3 |
| `ServiceAccount` | 1 |
| `ServiceMonitor` | 2 |

اگر مقدارها یکسان نیستند، نسخهٔ کوبرنتیز و تغییرات چارت را مقایسه کنید. برای مقایسه با هلم، گزینه‌های `--include-crds --skip-tests` را به کار ببرید. در صورت خطای دریافت افزونه، دسترسی به رجیستری یا آینهٔ تأییدشده را بررسی کنید. قبل از هر تغییر، مالک انتشار و نسخهٔ پشتیبان وضعیت را مشخص کنید.

### انتخاب مقصد و نگهداری وضعیت

برای هر نصب فقط یک ابزار را مسئول انتشار کنید. جابه‌جایی میان ابزارها یا تحویل نصب قبلی به ابزار جدید نیازمند برنامهٔ انتقال و نسخهٔ پشتیبان از وضعیت قبلی است. هر ابزار برای افزونهٔ هلم قفل جدا دارد.

| متغیر | تنظیم پیش از انتشار |
| --- | --- |
| `CONTEXT` | نام دقیق زمینهٔ کوبرنتیز |
| `KUBE_CONFIG` | فایل معتبر اتصال، بیرون مخزن |
| `NAMESPACE` | فضای نام موجود برنامه |
| `STATE_NAMESPACE` | فضای نام محدود برای وضعیت و قفل |
| `VALUES` | فایل کامل مقادیر با نسخهٔ تصویرها و ارجاع به سکرت‌ها |
| `STAGE` | مسیر تازه بیرون مخزن با پوشهٔ والد موجود |

آماده‌سازی تنظیمات و افزونه را بدون اتصال به خوشه بررسی می‌کند. پرونده‌های محلی، وضعیت و برنامهٔ ذخیره‌شده ممکن است محرمانه باشند. دسترسی به پوشه و فضای نام را محدود کنید. در اولین دستور متصل، ابزار به محل ذخیرهٔ وضعیت دسترسی دارد. درخواست‌های منابع، نشانی تصویرها، کارهای تغییر پایگاه داده و حذف‌های احتمالی را بازبینی کنید.

### OpenTofu

```bash
set -eu
umask 077
test -f "$VALUES" && test -f "$KUBE_CONFIG" || exit 1
test -n "$CONTEXT" && test -n "$NAMESPACE" && test -n "$STATE_NAMESPACE" || exit 1
test "$NAMESPACE" != "$STATE_NAMESPACE" || exit 1
test -n "$STAGE" && test ! -e "$STAGE" || exit 1
python3 deploy/cloud/run.py prepare tofu \
  --namespace "$NAMESPACE" --state-namespace "$STATE_NAMESPACE" \
  --context "$CONTEXT" --kubeconfig "$KUBE_CONFIG" \
  --values "$VALUES" --output "$STAGE" --kube-version 1.35.0
```

**اتصال به خوشه و بررسی برنامه**

```bash
set -eu
umask 077
test -f "$STAGE/state.hcl" || exit 1
tofu -chdir="$STAGE" init -backend-config=state.hcl -lockfile=readonly
tofu -chdir="$STAGE" plan -lock-timeout=2m -out=reviewed.tfplan
tofu -chdir="$STAGE" show -no-color reviewed.tfplan
```

**فقط پس از تأیید.** دستور زیر برنامهٔ ذخیره‌شده را بلافاصله اجرا می‌کند.

```bash
tofu -chdir="$STAGE" apply -lock-timeout=2m reviewed.tfplan
```

### Terraform

```bash
set -eu
umask 077
test -f "$VALUES" && test -f "$KUBE_CONFIG" || exit 1
test -n "$CONTEXT" && test -n "$NAMESPACE" && test -n "$STATE_NAMESPACE" || exit 1
test "$NAMESPACE" != "$STATE_NAMESPACE" || exit 1
test -n "$STAGE" && test ! -e "$STAGE" || exit 1
python3 deploy/cloud/run.py prepare terraform \
  --namespace "$NAMESPACE" --state-namespace "$STATE_NAMESPACE" \
  --context "$CONTEXT" --kubeconfig "$KUBE_CONFIG" \
  --values "$VALUES" --output "$STAGE" --kube-version 1.35.0
```

**اتصال به خوشه و بررسی برنامه**

```bash
set -eu
umask 077
test -f "$STAGE/state.hcl" || exit 1
terraform -chdir="$STAGE" init -backend-config=state.hcl -lockfile=readonly
terraform -chdir="$STAGE" plan -lock-timeout=2m -out=reviewed.tfplan
terraform -chdir="$STAGE" show -no-color reviewed.tfplan
```

**فقط پس از تأیید.** دستور زیر برنامهٔ ذخیره‌شده را بلافاصله اجرا می‌کند.

```bash
terraform -chdir="$STAGE" apply -lock-timeout=2m reviewed.tfplan
```

نصب از نام موجود استفاده نمی‌کند مگر آنکه پیش‌تر در همان وضعیت ثبت شده باشد. برای هر عملیات ۱۵ دقیقه انتظار در نظر گرفته شده است. شکست نصب ممکن است به بازیابی پایگاه داده نیاز داشته باشد.

<a id="deploy-vagrant"></a>

## آزمایشگاه وگرنت

<p align="center"><img src="../figures/vagrant.svg" alt="وگرنت" width="496"></p>

[راهنمای ماشین مجازی](../../explore.html?lang=fa#vagrant) · [تنظیمات](../../../deploy/cloud/Vagrantfile)

گیت، پوستهٔ سازگار با POSIX و وگرنت ۲٫۴ لازم است. در هر کادر از ریشهٔ مخزن شروع کنید. بسته از آخرین ثبت گیت ساخته می‌شود. تغییرهای ثبت‌نشده در ماشین مهمان دیده نمی‌شوند. پوشهٔ میزبان به مهمان متصل نیست. این آزمایش برای نصب و بررسی دو ابزار است و برنامه را در خوشه اجرا نمی‌کند.

```bash
set -eu
sh deploy/cloud/lab/pack.sh
(cd deploy/cloud && vagrant validate)
```

**یک میزبان را انتخاب کنید.** VirtualBox · Ubuntu 24.04 · 2 vCPU · 2 GiB

```bash
(cd deploy/cloud && vagrant up --provider=virtualbox)
```

در لینوکس x86-64 ابزارهای QEMU و qemu-img را نصب کنید. برای شبیه‌سازی نرم‌افزاری در صورت نیاز متغیر `RESANA_LAB_TCG=1` را صادر کنید.

```bash
set -eu
vagrant plugin install vagrant-qemu --plugin-version 0.8.0
(cd deploy/cloud && vagrant up --provider=qemu)
```

نام چارت و تعداد منابع را در دو خروجی تطبیق دهید. برای تغییر نسخه، بسته را دوباره بسازید و در پوشهٔ `deploy/cloud` دستور `vagrant up --provision` را اجرا کنید.

```bash
(cd deploy/cloud && vagrant ssh -c 'cd ~/.local/share/resana-lab/current && PATH="$HOME/.local/share/resana-lab/bin:$PATH" TF_PLUGIN_CACHE_DIR="$HOME/.local/share/resana-lab/plugins" python3 deploy/cloud/run.py preview tofu')
(cd deploy/cloud && vagrant halt)
```

<a id="deploy-flux"></a>

## مسیر چهارم، گیت‌آپس با فلاکس

<p align="center"><img src="../figures/flux.svg" alt="گیت‌آپس با فلاکس" width="496"></p>

در فضای نام مقصد، مخزن گیت `vaght`، حساب سرویس `vaght-release` و سکرت `vaght-values` با کلید `values.yaml` را آماده کنید. [راهنمای فلاکس](../../explore.html?lang=fa#flux) را برای بررسی نقش‌ها ببینید.

```bash
set -eu
umask 077
python3 deploy/cloud/run.py flux --namespace "$NAMESPACE" \
  --source vaght --service-account vaght-release \
  --values-secret vaght-values > vaght-release.json
```

این خروجی معلق است. پس از بررسی مسیر چارت، نسخه و مجوزها آن را به مخزن انتشار اضافه کنید. فعال‌سازی با تغییر جداگانهٔ `spec.suspend` به `false` انجام می‌شود. تغییر نسخهٔ گیت می‌تواند به ارتقا منجر شود.

```bash
kubectl --context "$CONTEXT" -n "$NAMESPACE" get gitrepository vaght
kubectl --context "$CONTEXT" -n "$NAMESPACE" describe helmrelease vaght
kubectl --context "$CONTEXT" -n "$NAMESPACE" get pods,svc,jobs
```

[OpenTofu](https://opentofu.org/docs/language/settings/backends/kubernetes/) · [Terraform](https://developer.hashicorp.com/terraform/language/backend/kubernetes) · [Vagrant](https://developer.hashicorp.com/vagrant/docs/cli/validate) · [Flux](https://fluxcd.io/flux/components/helm/helmreleases/)

## بررسی نتیجه و بازگشت

```bash
test -n "$CONTEXT" && test -n "$NAMESPACE" || exit 1
helm status vaght --kube-context "$CONTEXT" -n "$NAMESPACE"
helm history vaght --kube-context "$CONTEXT" -n "$NAMESPACE"
kubectl --context "$CONTEXT" -n "$NAMESPACE" get pods,svc,jobs
```

همگام‌سازی تقویم را جدا از رزروهای ثبت‌شده بسنجید. پیش از تکرار درخواست جلسه، رزرو و رویداد تقویم را ببینید. تأخیر پیوند ویدئو نباید رزرو دوم بسازد.

ورود، بازکردن یک پروندهٔ مجاز و یک گردش کار دستیار را با دادهٔ آزمایشی انجام دهید. اگر انتشار متوقف شد، رویدادها و لاگ کار ناموفق را پیش از تکرار نگه دارید. بازگردانی نسخهٔ هلم پایگاه داده را به نسخهٔ قبلی برنمی‌گرداند. سازگاری طرح داده را جداگانه بررسی کنید.

[Docker Compose](https://docs.docker.com/compose/) · [Kubernetes resources](https://kubernetes.io/docs/concepts/configuration/manage-resources-containers/) · [Helm](https://helm.sh/docs/helm/helm_upgrade/) · [Ansible](https://docs.ansible.com/projects/ansible/latest/collections/kubernetes/core/helm_module.html)

[معرفی](index.md) · [امکانات](features.md) · [دستیار و عامل‌ها](agents.md) · [رابط‌ها](interfaces.md) · **راه‌اندازی**
