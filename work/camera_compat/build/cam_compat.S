.syntax unified
.arm
.text
.p2align 2

.macro RETNULL name
.global \name
.type \name, %function
.thumb_func
\name:
    bx lr
.endm

.macro RETZERO name
.global \name
.type \name, %function
\name:
    mov r0, #0
    bx lr
.endm

.macro RETNEG1 name
.global \name
.type \name, %function
\name:
    mvn r0, #0
    bx lr
.endm

/* C++ non-trivial return by sret: zero *r0 (a null sp<>), return r0 */
.macro SRETNULL name
.global \name
.type \name, %function
\name:
    mov r1, #0
    str r1, [r0]
    bx lr
.endm

SRETNULL _ZN7android19ICameraServiceProxy11asInterfaceERKNS_2spINS_7IBinderEEE
/* SensorManager::getInstanceForPackage / createEventQueue / getDefaultSensor
 * are implemented in sensor_stub.c (7.0 returns a reference, not sret). */
SRETNULL _ZN7android13SensorManager16createEventQueueENS_7String8Ei
RETZERO  _ZN7android13SensorManager16getDefaultSensorEi
RETNEG1  _ZN7android16SensorEventQueue4readEP12ASensorEventj
RETNEG1  _ZNK7android16SensorEventQueue12enableSensorEPKNS_6SensorE
RETNEG1  _ZNK7android16SensorEventQueue12setEventRateEPKNS_6SensorEx
RETNEG1  _ZNK7android16SensorEventQueue13disableSensorEPKNS_6SensorE
RETNEG1  _ZNK7android16SensorEventQueue5getFdEv
