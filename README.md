# vnf_kernel_update

VNF 가상머신의 Linux 커널, 시스템 CA 인증서 및 추가 보안 패키지를 폐쇄망에서 업데이트하는 작업 절차입니다. 한 번에 VM 한 대씩 진행합니다.

**적용 범위**는 Debian 12 (bookworm) amd64, Debian 표준 linux-image-amd64 커널, APT, systemd, GRUB을 사용하는 VM입니다. 실제 VNF 사양은 아직 확인되지 않았습니다. 전용 커널, 공급사 관리 이미지, 다른 OS는 아래 설치 명령을 중단하고 공급사 절차를 확인합니다.

[SystemVM 빌드](https://github.com/qoxown12/systemvm_kernel_update/blob/255b9793740c9b38fc6a163e04befe02fa0cae39/BUILD.md)와 [설치](https://github.com/qoxown12/systemvm_kernel_update/blob/255b9793740c9b38fc6a163e04befe02fa0cae39/INSTALL.md)의 수집 → 반입 → 설치 → 부팅 점검 → 검증 순서를 따릅니다. 기존 CA 버전 고정과 [원격 스크립트의 자동 재부팅](https://github.com/qoxown12/systemvm_kernel_update/blob/255b9793740c9b38fc6a163e04befe02fa0cae39/REMOTE-INSTALL.md)을 피하기 위해 아래에서는 APT와 수동 재부팅을 사용합니다. SystemVM 배포 스크립트를 VNF에서 실행하지 않습니다.

## 자동화 실행 방법

에어갭 반입 시 build가 생성한 vnf.tar.gz, vnf.tar.gz.sha256과 vnf.py, README.md를 함께 복사합니다. 대상에서 sha256sum -c vnf.tar.gz.sha256을 실행하고 별도 경로로 받은 해시와 대조합니다. 다운로드 단계의 APT 확인만 자동 승인합니다. 대상에서는 APT 목록 갱신 없이 로컬 deb 파일로 설치합니다. 번들에는 준비 VM의 설치 목록이 들어 있으므로 공개하지 않습니다.

Python 3.11 표준 라이브러리로 작성한 [vnf.py](vnf.py)를 준비 VM과 대상 VM에 복사합니다. 아래 자동화 경로와 뒤의 수동 절차 중 하나만 사용합니다. 두 방식의 번들 형식은 서로 다릅니다. 자동화는 root로 실행하며 SSH 접속, HA 전환, 재부팅, 롤백은 운영자가 제어합니다.

1. 아래 1~2절에 따라 백업, 콘솔, HA와 트래픽을 확인합니다. 대상 VM의 새 작업 디렉터리에서 변경 전 상태를 저장합니다. iproute2, procps, systemd가 필요합니다.

   ```bash
   python3 vnf.py collect before.json
   ```

2. 대상과 설치 패키지 목록 및 버전이 동일한 Debian 12 준비 VM에서 아래를 실행합니다. 승인한 정확한 Debian 버전을 입력합니다. 필요 시 추가 패키지를 같은 형식으로 지정합니다. 이미 최신인 패키지만 지정하면 번들을 만들지 않습니다.

   ```bash
   apt-get update --error-on=any
   apt-cache policy linux-image-amd64 ca-certificates
   read -r -p 'linux-image-amd64 버전: ' KVER
   read -r -p 'ca-certificates 버전: ' CAVER
   python3 vnf.py build vnf.tar.gz "linux-image-amd64=$KVER" "ca-certificates=$CAVER"
   ```

3. 번들에는 설치 목록이 포함되므로 내부 경로로만 반입합니다. 빌드가 출력한 SHA-256을 별도 신뢰 경로로 전달합니다. 대상에서 다음 단계를 하나씩 실행하고 오류가 발생하면 중단합니다. check 결과에서 삭제, 미승인 의존성, 예상하지 않은 변경을 확인합니다.

   ```bash
   read -r -p '승인 SHA-256: ' SHA
   python3 vnf.py check vnf.tar.gz "$SHA" before.json
   ```

4. 콘솔과 복구 수단을 확보하고 5절의 트래픽 격리를 완료한 뒤에만 설치합니다. --traffic-safe는 운영자의 확인이며 실제 트래픽을 감지하지 않습니다. 설치 후 패키지와 부팅 파일을 점검합니다. check-boot로 재점검할 수 있습니다.

   ```bash
   python3 vnf.py install vnf.tar.gz "$SHA" before.json --traffic-safe
   python3 vnf.py check-boot vnf.tar.gz "$SHA"
   ```

5. 6절에 따라 GRUB 기본 선택과 드라이버를 직접 확인하고 커널 변경 시 수동 재부팅합니다. 재접속 후 동일한 디렉터리에서 검증합니다. --service 및 --tls는 여러 번 지정할 수 있습니다. CA 변경 시 시스템 CA로 신뢰하는 실제 HTTPS 호스트가 최소 하나 필요합니다.

   ```bash
   read -r -p '승인 SHA-256: ' SHA
   read -r -p 'VNF systemd 서비스 이름: ' UNIT
   read -r -p '업무용 HTTPS DNS 이름: ' HOST
   python3 vnf.py verify vnf.tar.gz "$SHA" before.json after.json --service "$UNIT" --tls "$HOST"
   diff -u before.json after.json
   ```

   상태 파일은 덮어쓰지 않습니다. 재검증 시 새 파일명을 사용합니다. 주소, 정책, 동적 경로 등 차이가 있으면 검토를 위해 실패로 반환합니다. HA 역할 및 실제 패킷 통과는 7절에서 별도 확인합니다. 실패하면 8절을 따릅니다.

테스트는 개발 환경에서 `python3 -m unittest -v`로 실행합니다. 테스트 패키지를 생성하고 APT 모의 설치만 진행합니다.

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

```bash
(
  set -eu
  mkdir -m 700 /root/vnf-bundle
  cd /root/vnf-bundle
  tar -xzf /root/vnf.tar.gz
  sha256sum -c SHA256SUMS
  cat packages.txt
  apt-get -s --no-download --no-remove install ./*.deb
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
  apt-get --no-download --no-remove install ./*.deb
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
