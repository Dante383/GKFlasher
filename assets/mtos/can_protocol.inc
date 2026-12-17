; CAN byte-stream constants shared by the MTOS entry loader and RAM kernel.
; Existing RSW CAN2 objects carry a header byte followed by up to seven bytes.
; The header contains LAST, a four-bit sequence, and a three-bit byte count.
; A zero-count frame carries an acknowledgement or a synchronization token.
CAN_TX_CONTROL EQU 0EE10H
CAN_RX_CONTROL EQU 0EE20H
CAN_TX_HEADER EQU 0EE17H
CAN_TX_PAYLOAD EQU 0EE18H
CAN_RX_HEADER EQU 0EE27H
CAN_RX_PAYLOAD EQU 0EE28H
CAN_TX_LOAD EQU 05A95H
CAN_TX_SEND EQU 06795H
CAN_RX_RELEASE EQU 05595H
CAN_RX_PENDING EQU 0200H
CAN_TX_COMPLETE EQU 01000H
CAN_COUNT_MASK EQU 7
CAN_SEQUENCE_SHIFT EQU 3
CAN_SEQUENCE_MASK EQU 0FH
CAN_LAST EQU 080H
CAN_ACK EQU 0
CAN_SYNC EQU 0FFH
