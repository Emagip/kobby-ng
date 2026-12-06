#!/bin/sh
# Run NEC's UCP v6.71 code programmer in DOSBox-X, with its COM1 on a real serial
# port (the Arduino bridge in tools/arduino/kobby_bridge, or any inverted adapter).
#
#   tools/run_ucp.sh /path/to/nec671 [ttyACM0]
#   tools/run_ucp.sh /path/to/nec671 proxy      # then: tools/ucp_proxy.py /dev/ttyACM0
#
# Direct: DOSBox-X opens the port at 1200 7E1 as UCP asks; the Uno's USB chip then
# passes the 7E1 frames to the bridge sketch unchanged. But the program also sees
# the port's CTS/DSR/DCD, which the Uno doesn't drive.
# proxy: COM1 is a DOSBox-X nullmodem on TCP port 7000; tools/ucp_proxy.py connects
# to it, raises CTS/DSR/DCD, relays to the bridge and logs every byte.
set -eu
dir=$(cd "${1:?usage: $0 /path/to/nec671 [ttyACM0]}" && pwd)
port=${2:-ttyACM0}
[ -f "$dir/UCPV671.EXE" ] || { echo "no UCPV671.EXE in $dir" >&2; exit 1; }
if [ "$port" = proxy ]; then
    serial="nullmodem port:7000 transparent:0"
    echo "COM1 = nullmodem on TCP 7000; now run: tools/ucp_proxy.py /dev/ttyACM0 --log ucp_session.log" >&2
else
    [ -e "/dev/$port" ] || { echo "/dev/$port not found" >&2; exit 1; }
    serial="directserial realport:$port"
fi
conf=$(mktemp --suffix=.conf)
trap 'rm -f "$conf"' EXIT
cat >"$conf" <<EOF
[sdl]
autolock=false
[dosbox]
machine=svga_s3
[cpu]
cycles=auto
[serial]
serial1=$serial
serial2=disabled
[autoexec]
mount c "$dir"
c:
UCPV671
EOF
dosbox-x -conf "$conf"
