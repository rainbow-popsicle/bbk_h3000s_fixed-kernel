#!/system/bin/sh
for d in /sys/class/input/event*; do
    if [ "$(cat $d/device/name 2>/dev/null)" = "qls3voice_event" ]; then
        dn=${d##*/}
        chown root:audio /dev/input/$dn
        chmod 0660 /dev/input/$dn
        echo "qlvoice-fw: chmod /dev/input/$dn" > /dev/kmsg
    fi
done
i=0
ok=0
while [ $i -lt 30 ]; do
    i=$((i+1))
    echo 1 > /sys/kernel/fw_loader/fw_download
    rc=$?
    st=$(cat /sys/kernel/fw_loader/fw_download_sts 2>/dev/null)
    echo "qlvoice-fw: attempt=$i rc=$rc st=$st" > /dev/kmsg
    if [ "$st" = "1" ]; then
        ok=1
        break
    fi
    sleep 3
done
n=0
while [ "$(getprop sys.boot_completed)" != "1" ] && [ $n -lt 180 ]; do
    sleep 1
    n=$((n+1))
done
if [ $ok = 1 ]; then
    echo "qlvoice-fw: firmware ok on attempt $i, restarting audioserver" > /dev/kmsg
    setprop ctl.restart audioserver
else
    echo "qlvoice-fw: firmware failed after $i attempts" > /dev/kmsg
fi