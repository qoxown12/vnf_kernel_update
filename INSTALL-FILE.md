# VNF 커널 업데이트 파일 실행 가이드

대상 VNF에 패치 번들을 복사하고 압축을 풀어 `update-kernel.sh`를 실행합니다. 대상은 Debian 12 amd64와 표준 Debian 커널 및 GRUB2를 사용하는 VNF입니다. 대상 VM에서 아래 명령을 root로 실행합니다.

## 적용 버전과 작업 전 확인

| 확인 항목 | 작업 전 예시(vnf-2) | 이 번들의 목표 |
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

## 1. 파일 반입과 체크섬 확인

대상용 `.tar.gz`와 해당 `.tar.gz.sha256`을 `/root/update/`에 함께 둡니다. 아래는 `vnf-kernel-20261223165502.tar.gz`를 반입한 예입니다. 다른 번들을 사용하면 명령의 파일명과 작업 디렉터리명을 함께 조정합니다.

```bash
cd /root/update &&
sha256sum -c vnf-kernel-20261223165502.tar.gz.sha256 &&
mkdir -p vnf-kernel-20261223165502 &&
tar -xzf vnf-kernel-20261223165502.tar.gz -C vnf-kernel-20261223165502
```

## 2. 사전 점검

```bash
cd /root/update/vnf-kernel-20261223165502/vnf-kernel-offline-update &&
bash update-kernel.sh check
```

`CHECK PASSED (exit 0)`을 확인합니다. `Build and target package lists differ`가 나오면 해당 VNF의 `/var/lib/dpkg/status`를 기준으로 번들을 다시 만듭니다.

## 3. 커널 설치 및 GRUB 점검

백업과 VM 콘솔 접속을 확인합니다. HA 구성은 Standby부터 작업하고, 단독 구성은 점검 시간을 확보합니다. 트래픽을 전환한 뒤 실행하세요. 설치 명령이 실행되면 모의 설치를 거쳐 패키지를 적용합니다.

```bash
cd /root/update/vnf-kernel-20261223165502/vnf-kernel-offline-update &&
bash update-kernel.sh install &&
bash update-kernel.sh check-boot
```

`INSTALL SUCCESS (exit 0)`와 `CHECK-BOOT PASSED (exit 0)`를 확인합니다. GRUB 출력에서 기본 커널 `6.1.0-59-amd64`, 작업 전 커널 항목, 메뉴 시간 10초를 확인합니다.

```bash
dpkg-query -W linux-image-6.1.0-59-amd64 linux-image-amd64 ca-certificates
```

이 명령은 새 패키지의 설치 여부를 확인합니다. 실행 커널은 재부팅 후 확인합니다.

## 4. 재부팅 및 검증

두 단계가 성공한 뒤 콘솔을 확보하고 수동으로 재부팅합니다.

```bash
systemctl reboot
```

재접속한 뒤 실행 커널과 패키지 버전을 위 표의 목표와 대조합니다. `dpkg --audit`는 출력이 없어야 하고, `systemctl --failed`에서는 실패한 유닛이 0개여야 합니다.

```bash
uname -r
dpkg-query -W "linux-image-$(uname -r)" linux-image-amd64 ca-certificates
dpkg --audit
systemctl --failed --no-pager
```

그다음 검증 스크립트를 실행합니다.

```bash
cd /root/update/vnf-kernel-20261223165502/vnf-kernel-offline-update &&
bash update-kernel.sh verify
```

CA 업데이트가 포함된 경우 VNF에서 접속 가능한 내부 HTTPS 서비스의 DNS 이름을 입력합니다. `VERIFY PASSED (exit 0)`와 실제 VNF 경유 트래픽을 확인한 뒤 완료로 기록합니다. CA나 OpenJDK만 변경하는 번들은 GRUB 점검과 커널 재부팅 단계를 건너뛰고, 영향받는 서비스의 재로드 또는 재시작 후 검증합니다.

```bash
ls -lt /var/log/vnf-kernel-offline-update/
```
