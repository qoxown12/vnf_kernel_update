# VNF 커널 업데이트 ISO 가이드

Debian 12 amd64 VNF에서 사용하는 읽기 전용 데이터 ISO입니다. VM의 CD/DVD에 ISO를 연결하고 기존 디스크로 부팅한 상태에서 실행합니다. ISO에는 해당 VNF의 패키지 목록이 들어 있으므로 내부 반입 경로를 사용합니다.

준비된 `vnf-kernel-20261223174638.iso`로 작업한다면 작업 전 상태를 확인한 뒤 2절부터 진행합니다.

## 적용 버전과 작업 전 확인

| 확인 항목 | 작업 전 예시(vnf-2) | 이 ISO의 목표 |
|---|---|---|
| 실행 커널 | `6.1.0-27-amd64` | `6.1.0-59-amd64` |
| 커널 이미지 및 `linux-image-amd64` 패키지 버전 | `6.1.115-1` | `6.1.195-1` |
| `ca-certificates` 패키지 버전 | `20230311` | `20250419~deb12u2` |

작업 전에 대상 VM의 실제 버전을 기록합니다.

```bash
uname -r
dpkg-query -W "linux-image-$(uname -r)" linux-image-amd64 ca-certificates
dpkg --audit
```

`dpkg --audit`에 출력이 있으면 표시된 패키지 문제를 해결한 뒤 진행합니다.

## 1. 준비 VM에서 ISO 생성

대상 VNF의 패키지 상태를 기준으로 만든 `.tar.gz`와 `.tar.gz.sha256`이 필요합니다. 인터넷 연결이 가능한 준비 VM에 Python 3.11과 `genisoimage`를 준비합니다. `isoinfo`는 Debian의 `genisoimage` 패키지에 포함됩니다.

```bash
read -r -p '반입 번들 tar.gz 경로: ' archive
bash build-kernel-iso.sh "$archive"
```

기본 출력은 입력 번들과 같은 이름의 `.iso`입니다. 출력 경로를 지정하려면 두 번째 인자로 넣습니다. 생성기는 ISO에 들어간 파일을 다시 읽어 검증하고, ISO 전체에 대한 선택 검증용 `.iso.sha256`도 함께 저장합니다.

## 2. ISO를 VNF에 연결

승인된 내부 반입 경로로 ISO 한 파일을 전달하고 하이퍼바이저에서 대상 VNF의 가상 CD/DVD에 연결합니다. ISO 전체에 대한 전송 검증이 필요한 환경에서만 신뢰할 수 있는 경로로 받은 `.iso.sha256`을 사용합니다.

VM 내에서 `lsblk`로 `VNF_KERNEL_UPDATE` 볼륨의 장치를 확인합니다. 아래의 `/dev/sr0`을 실제 장치에 맞게 조정합니다. VM 내부 명령은 root로 실행합니다.

```bash
lsblk -o NAME,TYPE,FSTYPE,LABEL,MOUNTPOINTS
mkdir -p /mnt/vnf-kernel-offline-update &&
mount -t iso9660 -o ro /dev/sr0 /mnt/vnf-kernel-offline-update
```

## 3. ISO에서 점검 및 설치

마운트된 ISO의 `SHA256SUMS`로 설치 파일과 패키지의 무결성을 확인한 후 점검을 실행합니다. 괄호 안에서만 마운트 디렉터리로 이동합니다.

```bash
(
  cd /mnt/vnf-kernel-offline-update &&
  sha256sum -c SHA256SUMS &&
  bash update-kernel.sh check
)
```

`CHECK PASSED (exit 0)`를 확인하고 백업, 콘솔 접속, 트래픽 전환을 마친 뒤 설치합니다. HA 구성은 Standby부터 작업합니다. `Build and target package lists differ`가 나오면 해당 VNF의 `/var/lib/dpkg/status`를 기준으로 번들을 다시 만듭니다. 설치 명령을 실행하면 모의 설치를 거쳐 패키지를 적용합니다.

```bash
bash /mnt/vnf-kernel-offline-update/update-kernel.sh install &&
bash /mnt/vnf-kernel-offline-update/update-kernel.sh check-boot
```

`INSTALL SUCCESS (exit 0)`와 `CHECK-BOOT PASSED (exit 0)`를 확인합니다. GRUB 출력에서 기본 커널 `6.1.0-59-amd64`, 작업 전 커널 항목, 메뉴 시간 10초를 확인합니다.

```bash
dpkg-query -W linux-image-6.1.0-59-amd64 linux-image-amd64 ca-certificates
```

이 명령은 새 패키지의 설치 여부를 확인합니다. 실행 커널은 재부팅 후 확인합니다. 검증까지 가상 CD/DVD에 ISO를 연결해 둡니다. CA나 OpenJDK만 변경하는 번들은 GRUB 점검과 커널 재부팅 단계를 건너뛰고, 영향받는 서비스의 재로드 또는 재시작 후 검증합니다.

```bash
systemctl reboot
```

## 4. 재접속 후 마운트 및 검증

재접속한 뒤 실행 커널과 패키지 버전을 위 표의 목표와 대조합니다. `dpkg --audit`는 출력이 없어야 하고, `systemctl --failed`에서는 실패한 유닛이 0개여야 합니다.

```bash
uname -r
dpkg-query -W "linux-image-$(uname -r)" linux-image-amd64 ca-certificates
dpkg --audit
systemctl --failed --no-pager
```

`lsblk`로 장치와 마운트 상태를 확인한 뒤 검증 스크립트를 실행합니다. 다시 마운트할 때 실제 장치명을 사용합니다.

```bash
(mountpoint -q /mnt/vnf-kernel-offline-update ||
  mount -t iso9660 -o ro /dev/sr0 /mnt/vnf-kernel-offline-update) &&
bash /mnt/vnf-kernel-offline-update/update-kernel.sh verify
```

CA 업데이트가 포함된 경우 VNF에서 접속 가능한 내부 HTTPS 서비스의 DNS 이름을 입력합니다. `VERIFY PASSED (exit 0)`와 실제 VNF 경유 트래픽을 확인한 뒤 완료로 기록합니다.

## 5. 작업 완료 후 ISO 분리

로그를 확인하고 마운트 디렉터리에서 나옵니다. 일반 해제가 실패하면 `umount --lazy`로 마운트 지점을 먼저 분리합니다. 해제가 끝나면 하이퍼바이저의 가상 CD/DVD에서 ISO를 분리합니다.

```bash
ls -lt /var/log/vnf-kernel-offline-update/
cd /
if mountpoint -q /mnt/vnf-kernel-offline-update; then
  umount /mnt/vnf-kernel-offline-update ||
    umount --lazy /mnt/vnf-kernel-offline-update
fi
```
