# vnf_kernel_update

VNF 가상머신의 Linux 커널, 시스템 CA 인증서 및 추가 보안 패키지를 폐쇄망에서 업데이트하는 작업 절차입니다. 한 번에 VM 한 대씩 진행합니다.

**적용 범위**는 Debian 12 (bookworm) amd64, Debian 표준 linux-image-amd64 커널, APT, systemd, GRUB을 사용하는 VM입니다. 실제 VNF 사양은 아직 확인되지 않았습니다. 전용 커널, 공급사 관리 이미지, 다른 OS는 아래 설치 명령을 중단하고 공급사 절차를 확인합니다.

[SystemVM 빌드](https://github.com/qoxown12/systemvm_kernel_update/blob/255b9793740c9b38fc6a163e04befe02fa0cae39/BUILD.md)와 [설치](https://github.com/qoxown12/systemvm_kernel_update/blob/255b9793740c9b38fc6a163e04befe02fa0cae39/INSTALL.md)의 수집 → 반입 → 설치 → 부팅 점검 → 검증 순서를 따릅니다. 기존 CA 버전 고정과 [원격 스크립트의 자동 재부팅](https://github.com/qoxown12/systemvm_kernel_update/blob/255b9793740c9b38fc6a163e04befe02fa0cae39/REMOTE-INSTALL.md)을 피하기 위해 아래에서는 APT와 수동 재부팅을 사용합니다. SystemVM 배포 스크립트를 VNF에서 실행하지 않습니다.

## 에어갭 작업 순서

- [ISO 연결 및 실행 가이드](INSTALL-ISO.md)에서 가상 CD/DVD를 통한 반입 절차를 확인합니다.
- [패치 파일 직접 실행 가이드](INSTALL-FILE.md)에서 `.tar.gz`와 체크섬 파일을 VNF에 복사하는 절차를 확인합니다.

두 방식 모두 사전 점검 → 설치 → 부팅 점검 → 수동 재부팅 → 검증 순서로 진행합니다. 대상에서는 root 권한과 Python 3.11, Bash, iproute2, procps, systemd가 필요합니다.

### 인터넷 연결 준비 VM에서 다운로드

준비 VM에서 실행합니다. 대상과 준비 VM의 패키지가 다르면 대상의 `/var/lib/dpkg/status`를 승인된 경로로 준비 VM에 복사하고 `--target-status`로 지정합니다. 대상의 패키지 상태를 기준으로 의존성을 계산하고, 다운로드한 파일만으로 모의 설치한 뒤 번들을 생성합니다.

```bash
sudo bash prepare-debian12-kernel-offline.sh ./output --target-status ./vnf.status
```

대상과 설치 패키지 목록 및 버전이 같은 준비 VM에서는 `--target-status`를 생략할 수 있습니다. 버전을 따로 지정하지 않으면 구성된 APT 소스의 커널과 CA 후보 버전을 사용합니다. 지정 버전으로 빌드하려면 명령 끝에 `패키지=버전`을 추가합니다. 반입 전에 버전과 변경 내용을 검토합니다.

생성한 `vnf-kernel-YYYYMMDDHHMMSS.tar.gz`와 체크섬 파일을 같은 디렉터리에 둡니다. 준비 VM에서 `genisoimage`를 사용할 수 있게 한 뒤 ISO로 변환합니다.

```bash
read -r -p '생성한 tar.gz 경로: ' archive
bash build-kernel-iso.sh "$archive"
```

생성된 `.iso` 한 파일을 승인된 내부 반입 경로로 전달합니다. ISO에는 빌드에 사용한 패키지 목록이 포함됩니다. ISO 전체의 전송 검증이 필요한 경우에는 별도 신뢰 경로에서 받은 `.iso.sha256`을 사용합니다.

### 대상 VNF에서 점검 및 설치

하이퍼바이저에서 ISO를 대상 VNF의 가상 CD/DVD에 연결합니다. VNF에서 `lsblk`로 `VNF_KERNEL_UPDATE` 볼륨의 장치명을 확인한 뒤 읽기 전용으로 마운트합니다. 아래의 `/dev/sr0`을 실제 장치명에 맞게 조정합니다.

```bash
mkdir -p /mnt/vnf-kernel-offline-update &&
mount -t iso9660 -o ro /dev/sr0 /mnt/vnf-kernel-offline-update &&
(
  cd /mnt/vnf-kernel-offline-update &&
  sha256sum -c SHA256SUMS &&
  bash update-kernel.sh check
)
```

`check`는 설치 전 상태를 수집하고, 번들과 대상의 패키지 구성을 비교하고, APT 모의 설치를 실행합니다. 커널이 포함된 경우 기존 커널의 GRUB2 항목과 기본 선택도 점검합니다. 상태는 `/var/lib/vnf-kernel-offline/<번들 SHA-256>/before.json`에 저장됩니다. 사전 점검이 통과하고 백업, 콘솔 접속, 트래픽 격리가 끝나면 `install`을 실행합니다. `install`은 모의 설치를 다시 확인한 뒤 패키지 설치를 바로 진행합니다.

```bash
bash /mnt/vnf-kernel-offline-update/update-kernel.sh install &&
bash /mnt/vnf-kernel-offline-update/update-kernel.sh check-boot
```

커널 번들의 `install`은 패키지 설치 전 GRUB 설정을 `/boot/grub/vnf-grub-backup.*`에 백업합니다. 설치 후 `/etc/default/grub.d/zzzz-vnf-kernel-menu.cfg`에 다음 값을 설정합니다.

```bash
GRUB_TIMEOUT_STYLE=menu
GRUB_TIMEOUT=10
GRUB_RECORDFAIL_TIMEOUT=10
```

`grub-mkconfig`로 만든 후보에서 기본 항목이 새 커널을 선택하는지, 각 항목에 일치하는 커널과 initramfs가 있는지, 이전 커널 항목과 10초 메뉴가 유지되는지 확인한 뒤 GRUB 설정을 교체합니다. 기존 설정에 저장된 기본값이나 1회 부팅 항목이 있으면 선택 상태 확인을 위해 중단합니다. `check-boot`는 GRUB 설정을 읽어 재검증합니다. 패키지 설치를 이미 마친 경우 `bash update-kernel.sh configure-boot`로 GRUB 구성만 다시 실행할 수 있습니다. CA 전용 번들은 GRUB 단계를 건너뜁니다.

### 재부팅 후 검증

`install` 및 `check-boot`가 성공한 뒤 6절에 따라 콘솔에서 수동 재부팅합니다. 이전 커널은 VM 콘솔의 GRUB 고급 옵션에서 선택할 수 있습니다. 다시 접속해 ISO를 재마운트한 뒤 같은 경로에서 검증합니다. `--service`와 `--tls`는 여러 번 지정할 수 있습니다. CA를 업데이트한 뒤 `verify`를 실행하면 에어갭 VNF에서 접근 가능한 HTTPS 호스트 이름을 입력하라는 프롬프트가 표시됩니다.

```bash
read -r -p 'VNF systemd 서비스 이름: ' unit
read -r -p '내부 HTTPS DNS 이름: ' host
bash /mnt/vnf-kernel-offline-update/update-kernel.sh verify --service "$unit" --tls "$host"
```

`verify`는 재부팅 후 커널 버전, 패키지, 네트워크 및 TLS를 확인합니다. HA 역할과 실제 트래픽은 7절에 따라 확인합니다. 기존 `python3 vnf.py` 호출도 사용할 수 있습니다. 테스트는 개발 환경에서 `python3 -m unittest -v`로 실행합니다.

### 실행 결과와 로그

`bash update-kernel.sh`는 각 실행의 시작·종료 시각, 번들 SHA-256, APT·GRUB 출력과 오류를 `/var/log/vnf-kernel-offline-update/`에 저장합니다. 실행할 때마다 새 로그를 만들고 화면에 경로를 표시합니다. 마지막 줄의 `CHECK PASSED (exit 0)`, `INSTALL SUCCESS (exit 0)`, `INSTALL FAILED (exit 1)` 같은 문구로 단계별 결과와 종료 코드를 확인할 수 있습니다. 이전 버전의 로그는 `/var/log/vnf-kernel-offline/` 또는 `/var/lib/vnf-kernel-offline/logs/`에서 확인할 수 있습니다.

```bash
ls -lt /var/log/vnf-kernel-offline-update/
```

## 수동 작업 절차 및 운영 판단 기준

## 1. 대상과 조치 범위 확정

대상 VM에서 root 권한으로 확인합니다. 각 코드 블록은 단계별로 실행하고 오류가 나면 다음 단계로 넘어가지 않습니다.

```bash
cat /etc/os-release
dpkg --print-architecture
uname -r
dpkg-query -W linux-image-amd64 "linux-image-$(uname -r)" ca-certificates
dpkg --audit
df -h / /boot /var
systemctl --failed
command -v dkms && dkms status
```

- [Debian 커널 보안 현황](https://security-tracker.debian.org/tracker/source-package/linux)에서 각 CVE의 bookworm 영향 여부와 수정 버전을 확인합니다. 실행 커널 이름과 Debian 패키지 버전은 따로 기록합니다. 수정 버전이 없으면 해당 항목은 미해결로 남깁니다.
- [CA 패키지 현황](https://tracker.debian.org/pkg/ca-certificates)과 변경 내역에서 신뢰 추가·제거 대상 및 승인 버전을 정합니다. 사설 CA, 서버 인증서 만료, 애플리케이션 전용 truststore는 각각 별도 확인합니다.
- OpenSSL, OpenJDK 등은 설치 여부와 해당 공지를 확인해 필요한 패키지만 추가합니다. SystemVM의 과거 목표 버전을 그대로 적용하지 않습니다.
- 패키지 미설정, 공간 부족, 지원 여부가 불명확한 NIC 드라이버나 DPDK·SR-IOV·DKMS 조합이 있으면 먼저 해결합니다.

## 2. 복구 준비와 기준 상태 수집

관리망이 끊겨도 접속할 수 있는 콘솔을 시험합니다. 기존 커널과 initramfs, GRUB 복구 항목을 확인하고 기존 커널은 유지합니다. 복구 가능한 VM 백업과 VNF 설정 백업을 확보합니다. 사설 CA 원본과 /etc/ca-certificates.conf도 포함합니다.

아래 함수를 Bash에서 실행합니다. 재부팅 후에는 함수를 다시 정의하고 마지막 호출만 `capture_vnf after`로 바꿉니다.

```bash
capture_vnf() (
  set -e
  umask 077
  dir="/root/vnf-patch/$1"
  mkdir -p "$dir"
  cd "$dir"
  uname -r > kernel
  dpkg-query -W > packages
  ip -br link > links
  ip -br addr > addresses
  ip route show table all > routes
  ip -6 route show table all > routes6
  ip rule show > rules
  sysctl net.ipv4.ip_forward net.ipv6.conf.all.forwarding > forwarding
  systemctl --failed --no-pager > failed
  if command -v nft >/dev/null; then nft list ruleset > nft; fi
  if command -v iptables-save >/dev/null; then iptables-save > iptables; fi
  if command -v ip6tables-save >/dev/null; then ip6tables-save > ip6tables; fi
)
capture_vnf before
```

작업마다 이전 기록을 별도 보관합니다. HA 역할, VIP 소유자, 라우팅 피어, VPN 터널, 실제 통신 경로별 성공 결과도 기록합니다. 운영 IP, 키, 설정, 로그와 패치 파일은 공개 Git에 올리지 않습니다.

## 3. 인터넷 연결 준비 VM에서 번들 생성

대상과 설치 패키지 및 버전, 아키텍처, APT 설정이 같은 격리된 준비 VM을 사용합니다. 운영 자격증명과 실제 서비스 연결을 제거합니다. 대상의 before/packages와 준비 VM의 dpkg-query -W 결과를 대조합니다. 서로 다른 구성은 별도 번들로 준비합니다.

승인된 Debian 저장소와 보안 업데이트 경로를 확인합니다. 아래는 두 패키지가 모두 설치되어 있는 경우의 예입니다. 추가 조치 패키지는 targets에 넣습니다.

```bash
(
  set -eu
  targets=(linux-image-amd64 ca-certificates)
  apt-get update --error-on=any
  apt-cache policy "${targets[@]}"
  apt-get -s install --only-upgrade "${targets[@]}"
)
```

후보 버전과 실제 설치 예정인 버전별 커널 패키지가 승인 기준을 충족하는지 확인합니다. 패키지 삭제, 다운그레이드 또는 예상 밖 변경이 있으면 중단합니다. 이미 목표를 충족한 항목은 변경 없이 기록합니다.

```bash
(
  set -eu
  targets=(linux-image-amd64 ca-certificates)
  work=$(mktemp -d /var/tmp/vnf.XXXXXXXX)
  echo "$work"
  chmod 755 "$work"
  cd "$work"
  mkdir -p bundle/partial
  apt-get -o Dir::Cache::archives="$work/bundle/" --download-only \
    --no-remove install --only-upgrade "${targets[@]}"
  cd bundle
  test -f "$(find . -maxdepth 1 -name '*.deb' -print -quit)"
  for file in ./*.deb; do
    dpkg-deb -f "$file" Package Version Architecture
  done > packages.txt
  sha256sum ./*.deb packages.txt > SHA256SUMS
  tar -czf ../vnf.tar.gz ./*.deb packages.txt SHA256SUMS
  cd ..
  sha256sum vnf.tar.gz
)
```

출력 경로의 vnf.tar.gz를 반입하고 외부 SHA-256 값은 별도 신뢰 경로에 기록합니다. packages.txt에서 커널 이미지의 정확한 패키지명과 버전을 확인합니다. 변경 대상이 없으면 번들을 만들 필요가 없습니다. 동일 구성의 시험 VM에서 아래 절차와 복구를 먼저 확인합니다.

## 4. 대상 VM 반입 및 설치 계획 확인

/root/vnf.tar.gz로 전송한 후 SHA-256을 준비 VM 기록과 대조합니다. 불일치하면 압축을 풀지 않습니다.

```bash
sha256sum /root/vnf.tar.gz
```

빈 디렉터리에서 실행합니다. 아래 경로가 이미 있으면 이전 작업을 보관하고 새 경로를 사용합니다.

아래 함수를 Bash에서 정의합니다. 다른 셸에서 설치할 경우 다시 정의합니다. APT의 소스, 목록과 캐시를 빈 작업 경로로 지정해 반입한 패키지만 사용합니다.

```bash
vnf_local_apt_install() (
  set -eu
  apt_work=$(mktemp -d)
  trap 'rm -rf -- "$apt_work"' EXIT
  mkdir -p "$apt_work"/{lists,archives,sources.d}
  touch "$apt_work/sources.list"
  apt-get "$@" --no-remove \
    -o APT::Get::Download=true \
    -o "Dir::Etc::sourcelist=$apt_work/sources.list" \
    -o "Dir::Etc::sourceparts=$apt_work/sources.d" \
    -o "Dir::State::lists=$apt_work/lists" \
    -o "Dir::Cache::archives=$apt_work/archives" \
    -o Dir::Cache::pkgcache= -o Dir::Cache::srcpkgcache= install ./*.deb
)
```

```bash
(
  set -eu
  mkdir -m 700 /root/vnf-bundle
  cd /root/vnf-bundle
  tar -xzf /root/vnf.tar.gz
  sha256sum -c SHA256SUMS
  cat packages.txt
  vnf_local_apt_install -s
)
```

의존성 누락, 예상하지 않은 패키지 변경 또는 설치 보류가 있으면 준비 VM에서 다시 빌드합니다. 강제 설치하지 않습니다.

## 5. 트래픽 전환과 패치 적용

- 이중화 구성은 정상 피어와 동기화 상태를 확인하고 Standby부터 진행합니다. 두 대를 동시에 변경하지 않습니다.
- 단독 구성은 서비스 중단 시간을 확보합니다. 패키지 설치 중에도 서비스가 재시작될 수 있으므로 설치 전에 트래픽을 우회합니다.
- 작업 대상과 콘솔 접근을 재확인하고 설치 계획과 일치할 때만 승인합니다.

```bash
(
  set -eu
  cd /root/vnf-bundle
  sha256sum -c SHA256SUMS
  vnf_local_apt_install
  dpkg --audit
  apt-get check
  dpkg-query -W linux-image-amd64 ca-certificates
)
```

CA 변경 시 패키지 설치 로그에서 인증서 갱신 오류를 확인합니다. 로컬 CA를 변경했다면 [update-ca-certificates](https://manpages.debian.org/bookworm/ca-certificates/update-ca-certificates.8.en.html)를 실행합니다. 인증서를 메모리에 보관하는 서비스는 제품 절차에 따라 다시 로드합니다.

## 6. 커널 부팅 점검과 수동 재부팅

커널 변경 시 packages.txt의 linux-image- 뒤에 붙은 실제 릴리스 문자열을 입력합니다. 메타패키지명이나 Debian 패키지 버전을 입력하지 않습니다.

```bash
(
  set -eu
  read -r -p '목표 커널 릴리스: ' target
  test -n "$target"
  dpkg-query -W "linux-image-$target"
  test -s "/boot/vmlinuz-$target"
  test -s "/boot/initrd.img-$target"
  grub-script-check /boot/grub/grub.cfg
  grep -F "vmlinuz-$target" /boot/grub/grub.cfg
  grep -E '^(GRUB_DEFAULT|GRUB_SAVEDEFAULT)=' /etc/default/grub || true
  grub-editenv list
  if command -v dkms >/dev/null; then dkms status; fi
)
```

GRUB 기본 항목과 저장된 선택값이 목표 커널을 가리키는지 직접 확인합니다. 기존 커널 복구 항목, 필수 드라이버, initramfs 생성과 설치 로그가 모두 정상인 경우에만 콘솔을 열고 `systemctl reboot`를 실행합니다. CA만 변경한 경우 서비스 재로드와 검증으로 충분한지 확인합니다.

## 7. 재접속 및 완료 판정

```bash
uname -r
dpkg-query -W "linux-image-$(uname -r)" ca-certificates
dpkg --audit
systemctl --failed
journalctl -b -p err --no-pager
```

2단계의 capture_vnf 함수를 다시 정의하고 `capture_vnf after`를 실행한 뒤 비교합니다.

```bash
diff -ru /root/vnf-patch/before /root/vnf-patch/after
```

| 항목 | 통과 기준 |
|---|---|
| 커널 | 실행 릴리스가 목표와 일치하고 해당 이미지 패키지가 CVE별 수정 기준 충족 |
| CA | 승인한 패키지 버전과 신뢰 목록 반영, 내부 및 외부 업무용 TLS 연결 성공 |
| 네트워크 | 인터페이스, 주소, 라우팅, 포워딩, 방화벽·NAT 정책에 의도하지 않은 차이 없음 |
| 서비스 | 실제 클라이언트에서 VNF를 경유하는 허용 트래픽 성공, 차단 정책 유지 |
| HA | 피어 동기화 정상, VIP 중복 없음, 역할 전환 후에도 통신 정상 |

TLS 검증 예시입니다. 실제 서비스의 DNS 이름을 입력합니다. 별도 신뢰 저장소를 쓰는 서비스는 해당 애플리케이션에서도 확인합니다.

```bash
read -r -p 'HTTPS 서비스 DNS 이름: ' host
openssl s_client -connect "$host:443" -servername "$host" \
  -verify_hostname "$host" -verify_return_error \
  -CAfile /etc/ssl/certs/ca-certificates.crt </dev/null
```

인증서 검증 결과가 0 (ok)인지 확인합니다. 제거 대상 CA는 승인된 신뢰 목록과 대조합니다. 이중화 구성은 첫 VM 검증 후 계획된 역할 전환과 실제 통신 시험을 마쳐야 나머지 VM을 진행합니다.

## 8. 실패 시 복구 및 기록

1. 후속 VM 작업을 중단하고 정상 피어 또는 우회 경로로 트래픽을 유지합니다.
2. 부팅 또는 NIC 장애 시 콘솔의 GRUB 고급 메뉴에서 이전 커널을 선택합니다. 재접속 후 실행 커널과 7단계 통신을 확인하고 다음 부팅 기본값도 점검합니다.
3. 이전 커널로 부팅해도 CA와 사용자 공간 패키지 변경은 남습니다. TLS 장애는 체인, 시간, 사설 CA와 서비스별 저장소를 확인합니다. 검증을 끄지 않습니다. 필요 시 승인된 백업으로 복구하고 HA 재합류 전에 중복 VIP와 설정 동기화를 확인합니다.
4. 복구한 취약점은 미해결로 기록합니다. 재배포로 변경이 사라지는 환경은 원본 템플릿에도 반영하고 새 VM에서 다시 검증합니다.

작업 기록은 내부 변경관리 시스템에 남깁니다.

| 대상 식별자 / 역할 | 보안 공지·CVE | 적용 전 → 목표 → 실제 버전 | 번들 SHA-256 | 통신·TLS·HA 결과 | 복구 여부 / 미해결 항목 | 작업자 / 일시 |
|---|---|---|---|---|---|---|
| | | | | | | |
