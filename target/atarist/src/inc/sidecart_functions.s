; SidecarTridge Multi-device shared functions

; constants
_p_cookies                              equ $5a0    ; pointer to the system Cookie-Jar
    ifnd _sysbase                                   ; a module may have its own
_sysbase                                equ $4f2    ; pointer to the TOS header; its version is at 2
    endif

COOKIE_JAR_MEGASTE                      equ $00010010 ; Mega STE computer
COOKIE_JAR_TT                           equ $00020000 ; TT; the Falcon is $00030000: both a 68030
MEGASTE_SPEED_CACHE_REG                 equ $FFFF8E21 ; Mega STE: bit 0 the cache, bit 1 16 MHz (no cache at 8 MHz)
SHARED_VARIABLE_SHARED_FUNCTIONS_SIZE   equ 16      ; Size of the shared variables for the shared functions
SHARED_VARIABLE_HARDWARE_TYPE           equ 0       ; Hardware type of the Atari ST computer
SHARED_VARIABLE_SVERSION                equ 1       ; TOS version from Sversion
HARDWARE_TYPE_ADDR                      equ (SHARED_VARIABLES + (SHARED_VARIABLE_HARDWARE_TYPE * 4)) ; what detect_hw wrote

COMMAND_SYNC_CODE_SIZE                  equ (4 + _end_sync_code_in_stack - _start_sync_code_in_stack)
COMMAND_SYNC_WRITE_CODE_SIZE            equ (4 + _end_sync_write_code_in_stack - _start_sync_write_code_in_stack)

COMMAND_SYNC_USE_DSKBUF                 equ 0       ; Use different disk buffers to store the sync wait code
                                                    ; 2: Use the stack to store the code. Dangerous
                                                    ; 1: Use the disk buffer to store the code. Safe
                                                    ; 0: Use the ROM address to store the code. Safe

; WARNING: with the guard, a send from USER MODE is a bus error on EVERY machine,
; a plain ST included: it reads a system variable to know the processor. A module
; that sends from user mode must put "SENDER_GUARD equ 0" before this include.
    ifnd SENDER_GUARD
SENDER_GUARD                            equ 1       ; 1: protect each send on a 68030 (see cartridge_guard)
    endif                                           ; 0: no protection, in any mode


; Detect the hardware of the computer we are running on
; This code checks for the cookie-jar and reads the _MCH cookie to determine the hardware
; If the cookie-jar is not present, we assume it's an old machine before 1.06
; It writes the value in the shared variable SHARED_VARIABLE_HARDWARE_TYPE
;
; Inputs:
;   None
;
; Outputs:
;   d0.l contains the hardware type as stored in the shared variable SHARED_VARIABLE_HARDWARE_TYPE
detect_hw:
	; TOS has a cookie jar from 1.06 up. An older one does not clear the pointer:
	; after a reset it can be a program's, to memory that holds anything now.
	move.l _sysbase.w,a0
	cmp.w #$0106,2(a0)
	blo.s _old_hardware
	move.l _p_cookies.w,d0      ; Check the cookie-jar to know what type of machine we are running on
	beq _old_hardware           ; No cookie-jar, so it's a TOS <= 1.04
	movea.l d0,a0               ; Get the address of the cookie-jar
_loop_cookie:
	move.l (a0)+,d0             ; The cookie jar value is zero, so old hardware again
	beq _old_hardware
	cmp.l #'_MCH',d0            ; Is it the _MCH cookie?
	beq.s _found_cookie         ; Yes, so we found the machine type
	addq.w #4,a0                ; No, so skip the cookie name
	bra.s _loop_cookie          ; And try the next cookie
_found_cookie:
	move.l	(a0)+,d4            ; Get the cookie value
	bra.s	_save_hw
_old_hardware:
    clr.l d4                    ; 0x0000	0x0000	Atari ST (260 ST,520 ST,1040 ST,Mega ST,...)
_save_hw:
    move.l d4, -(sp)            ; Save the hardware type    
    move.l #SHARED_VARIABLE_HARDWARE_TYPE, d3   ; D3 Variable index
                                                ; D4 Variable value
    send_sync CMD_SET_SHARED_VAR, 8
    tst.w d0
    bne.s _detect_hw_timeout
    move.l (sp)+, d0            ; Restore the hardware type in d0.l as result
    rts
_detect_hw_timeout
    move.l (sp)+, d4            ; Restore the hardware type in d4.l to retry
    bra.s _save_hw

; Get the TOS version
; This code reads the TOS version from the ROM and writes it in the shared variable SHARED_VARIABLE_SVERSION
;
; Inputs:
;   None
; Outputs:
;   None
get_tos_version:
    gemdos Sversion, 2
    and.l #$FFFF,d0
    cmp.w #$FC, $4.w            ; Check if the TOS version is a 192Kb or 256Kb
    bne.s .get_tos_version_is_256k
.get_tos_version_is_192k:
    move.w $FC0002, d1          ; Read the TOS version from the ROM
    bra.s .exit_get_tos_version
.get_tos_version_is_256k:
    move.w $E00002, d1          ; Read the TOS version from the ROM

.exit_get_tos_version:
    and.l #$FFFF,d1             ; Mask the upper word
    swap d1
    or.l d1, d0                 ; Set the TOS version in the upper word of d0
    move.l #SHARED_VARIABLE_SVERSION, d3    ; Variable index
    move.l d0, d4                           ; Variable value
    send_sync CMD_SET_SHARED_VAR, 8
    ; No retry here: send_sync already retries CMD_RETRIES_COUNT times, each with
    ; the full timeout, and looping on top of that would hang the boot for ever
    ; when the RP did not answer. On failure the shared variable is left as it
    ; was. d0 carries the error code, and Z is set exactly when it is 0.
    tst.w d0
    rts

; A TT's or a Falcon's 68030 runs the wait loop from its instruction cache,
; which does not see the copy a sender has just made: it may still hold, line
; by line, a loop left at the same place before - the other sender's, which
; counts in another register, or another module's, with its own timeout - and
; run a mix of them. A command then gave up early and was sent again: on the
; Falcon every other GEMDRIVE Fopen and Fcreate reached the RP twice, and
; reads came back from the wrong place. Clear it, as TOS's own clrcache does.
; The drivers call it after a read into memory too, where code may have just
; arrived, as TOS's floppy driver clears its caches after every Rwabs read.
; It empties the data cache as well, which may answer a read of the cartridge
; from an old copy: main.s calls it before each look at the sentinel. The
; machine is detect_hw's; before it has run, and on every other machine,
; nothing is done. A 68000 has no CACR, and is told by _longframe before any
; variable is read: the setup menu, in main.s, sends before any driver has
; written the machine, and reading the wrong place put a Mega STE into four
; bombs. TOS before 1.06 runs on a 68000 only and can leave anything in _longframe
; after a reset, so its version is asked first. Keeps every register.
clear_caches:
clear_icache_after_copy:                ; its name when it cleared only that one
    move.l a0, -(sp)
    move.l _sysbase.w, a0
    cmp.w #$0106, 2(a0)
    movea.l (sp)+, a0                   ; the flags stay
    blo.s .clear_icache_done
    tst.w $59e.w                        ; _longframe: 0 on a 68000
    beq.s .clear_icache_done
    cmp.l #COOKIE_JAR_TT, HARDWARE_TYPE_ADDR
    bcs.s .clear_icache_done
    move.l d7, -(sp)
    dc.w $4e7a, $7002                   ; movec cacr, d7
    or.w #$0808, d7                     ; CD and CI: clear the data and instruction caches
    dc.w $4e7b, $7002                   ; movec d7, cacr
    move.l (sp)+, d7
.clear_icache_done:
    rts

    ifne SENDER_GUARD
; On a 68030, what a send reads must come from the cartridge, each read once and
; at its own address. TOS 4.04 marks the cartridge "cache inhibit" in the MMU's
; table. With the mark cleared, a real Falcon loses bit 0 of every address, even
; with the data cache off, and no command arrives. This does what the mark does,
; for one send and without the MMU's table: it loads TT0, which makes the data
; reads below 16 MB uncached, runs the rest of the sender, and puts TT0 back. The
; data cache is emptied before, because TT0 does not stop it answering from a
; copy it has, and after.
; From md-devops, where a Falcon with the mark cleared and the data cache off
; passed every test with it. Not proven with the data cache on: that test hung
; the Falcon, and it is not known whether the sender or TOS hung.
; The first instruction of each sender. Supervisor mode only. It changes d7 and
; a0, and no interrupt is masked: a handler sees the data below 16 MB uncached.
; The _CPU cookie decides, not _MCH: a Falcon can have a 68060, which has no TT0.
cartridge_guard:
    bsr.s cpu_type
    cmp.w #30, d7
    bne.s guard_done
    move.l (sp)+, a0                    ; The rest of the sender
    subq.l #4, sp
    dc.w $f017, $0a00                   ; pmove tt0, (sp)
    move.l #$00008614, -(sp)            ; $00xxxxxx, data, reads, cache inhibit
    dc.w $f017, $0800                   ; pmove (sp), tt0
    addq.l #4, sp
    bsr.s empty_data_cache
    jsr (a0)
    dc.w $f017, $0800                   ; pmove (sp), tt0: the caller's
    addq.l #4, sp
empty_data_cache:                       ; Falls in here. A 68030 only
    dc.w $4e7a, $7002                   ; movec cacr, d7
    or.w #$0800, d7                     ; CD: clear the data cache
    dc.w $4e7b, $7002                   ; movec d7, cacr
guard_done:
    tst.w d0                            ; The senders promise Z set exactly when d0 is 0
    rts

; The _CPU cookie in d7, or 0 when there is none. Changes a0.
cpu_type:
    moveq #0, d7
    tst.w $59e.w                        ; _longframe: 0 on a 68000
    beq.s .cpu_done
    move.l _sysbase.w, a0
    cmp.w #$0106, 2(a0)                 ; No jar before TOS 1.06 (see detect_hw)
    blo.s .cpu_done
    move.l _p_cookies.w, d7
    beq.s .cpu_done
    move.l d7, a0
.cpu_cookie:
    move.l (a0)+, d7
    beq.s .cpu_done
    cmp.l #'_CPU', d7
    beq.s .cpu_found
    addq.l #4, a0
    bra.s .cpu_cookie
.cpu_found:
    move.l (a0), d7
.cpu_done:
    rts
    endif

; Send an sync command to the Sidecart
; Wait until the command sets a response in the memory with a random number used as a token
; Input registers:
; d0.w: command code
; d1.w: payload size
; From d3 to d6 the payload based on the size of the payload field d1.w
; Output registers:
; d0: error code, 0 if no error
; d1-d7 are modified. a0-a3 modified.
send_sync_command_to_sidecart:
    ifne SENDER_GUARD
    bsr cartridge_guard
    endif
    ; The random token is used to synchronize with the sidecart
    move.l RANDOM_TOKEN_SEED_ADDR, d2

    ifne COMMAND_SYNC_USE_DSKBUF == 1   ; Use the disk buffer to store the code
        move.l _dskbufp.w, a2
        move.l _dskbufp.w, a3
    else
        ifne COMMAND_SYNC_USE_DSKBUF == 2   ; Use the stack to store the code
            lea -(256)(sp), a2
            move.l a2, a3
        else
            ; No need to copy the code to the stack, we can use the ROM address
        endif
    endif

    ifne COMMAND_SYNC_USE_DSKBUF != 0   ; Copy the code for stack and disk buffer
        move.l #COMMAND_SYNC_CODE_SIZE, d7
        lea _start_sync_code_in_stack, a1    ; a1 points to the start of the code in ROM
        lsr.w #1, d7
        subq #1, d7
_copy_sync_code:
        move.w (a1)+, (a2)+
        dbf d7, _copy_sync_code
        bsr clear_icache_after_copy
    endif

    ; The sync command synchronize with a random token
    addq.w #4, d1                 ; Add 4 bytes to the payload size to include the token

    ; a1 points to the addres of the token modified by the rp2040
    lea RANDOM_TOKEN_ADDR, a1

    ; For performance reasons, we will positive and negative index values to avoid some operations
    move.l #ROMCMD_START_ADDR, a0 ; Start address of the ROM3
    add.l #$8000, a0              ; Add 32Kb to the address to point to the middle of the ROM

    ; SEND HEADER WITH MAGIC NUMBER
    move.w #CMD_MAGIC_NUMBER, d7 ; Command header
    tst.b (a0, d7.w)             ; Command header

    ; Clean the CHECKSUM register in d7
    clr.l d7

    ; SEND COMMAND CODE
    add.w d0, d7                ; Add the payload size to the checksum
    tst.b (a0, d0.w)            ; Command code. d0 is a scratch register

    ; SEND PAYLOAD SIZE
    add.w d1, d7                ; Add the payload size to the checksum
    tst.b (a0, d1.w)
    tst.w d1
    beq _no_more_payload_stack  ; If the command does not have payload, we are done.

    ; SEND PAYLOAD LOW D2
    add.w d2, d7                ; Add the payload to the checksum
    tst.b (a0, d2.w)
    cmp.w #2, d1
    beq _no_more_payload_stack

    ; SEND PAYLOAD HIGH D2
    swap d2
    add.w d2, d7              ; Add the payload to the checksum
    tst.b (a0, d2.w)
    cmp.w #4, d1
    beq _no_more_payload_stack

    ; SEND PAYLOAD LOW D3
    add.w d3, d7              ; Add the payload to the checksum
    tst.b (a0, d3.w)
    cmp.w #6, d1
    beq _no_more_payload_stack

    ; SEND PAYLOAD HIGH D3
    swap d3
    add.w d3, d7              ; Add the payload to the checksum
    tst.b (a0, d3.w)
    cmp.w #8, d1
    beq _no_more_payload_stack

    ; SEND PAYLOAD LOW D4
    add.w d4, d7              ; Add the payload to the checksum
    tst.b (a0, d4.w)
    cmp.w #10, d1
    beq _no_more_payload_stack

    ; SEND PAYLOAD HIGH D4
    swap d4
    add.w d4, d7              ; Add the payload to the checksum
    tst.b (a0, d4.w)
    cmp.w #12, d1
    beq.s _no_more_payload_stack

    ; SEND PAYLOAD LOW D5
    add.w d5, d7              ; Add the payload to the checksum
    tst.b (a0, d5.w)
    cmp.w #14, d1
    beq.s _no_more_payload_stack

    ; SEND PAYLOAD HIGH D5
    swap d5
    add.w d5, d7              ; Add the payload to the checksum
    tst.b (a0, d5.w)
    cmp.w #16, d1
    beq.s _no_more_payload_stack

    ; SEND PAYLOAD LOW D6
    add.w d6, d7              ; Add the payload to the checksum
    tst.b (a0, d6.w)
    cmp.w #18, d1
    beq.s _no_more_payload_stack

    ; SEND PAYLOAD HIGH D6
    swap d6
    add.w d6, d7              ; Add the payload to the checksum
    tst.b (a0, d6.w)

_no_more_payload_stack:
    ; SEND CHECKSUM
    tst.b (a0, d7.w)
    ifne COMMAND_SYNC_USE_DSKBUF !=0 ; If we are copying the code, we have to jump there
        jmp (a3)                    ; Jump to the code in the stack
    endif
; This is the code that cannot run in ROM while waiting for the command to complete
_start_sync_code_in_stack:
    ; End of the command loop. Now we need to wait for the token
    swap d2                                  ; D2 is the only register that is not used as a scratch register
    move.l #COMMAND_TIMEOUT, d7              ; Most significant word is the inner loop, least significant word is the outer loop
    moveq #0, d0                             ; No Timeout
_start_sync_code_in_stack_loop:
    cmp.l (a1), d2                           ; Compare the random number with the token
    bne.s _sync_token_not_ready
    ; A token match alone is not an answer. The RP writes the token and then the
    ; new seed as two separate stores, and the token we sent IS the seed we read:
    ; accepted between the two stores, the next command would read the old seed,
    ; reuse it as its token and match this same answer at once. Requiring the
    ; seed to have advanced makes the pair a two-phase commit, and also covers a
    ; freshly zeroed area where token and seed are both 0.
    cmp.l RANDOM_TOKEN_SEED_ADDR, d2         ; Seed must advance to prove a real response
    bne.s _sync_token_found                  ; Token found, we can finish succesfully
_sync_token_not_ready:
    subq.l #1, d7                            ; Decrement the inner loop
    bne.s _start_sync_code_in_stack_loop     ; If the inner loop is not finished, continue

    ; Sync token not found, timeout
    subq.l #1, d0                            ; Timeout
_sync_token_found:

;    move.l #RANDOM_TOKEN_POST_WAIT, d7
;_postwait_me:
;    dbf d7, _postwait_me
;_no_wait_me:
    ; Callers may branch on the flags instead of testing d0 (acsi.s does), so
    ; return with Z set exactly when d0 is 0, whatever compare ran last.
    tst.w d0
    rts                                 ; Return to the code
_end_sync_code_in_stack:

; Send an sync write command to the Sidecart
; Wait until the command sets a response in the memory with a random number used as a token
; Input registers:
; d0.w: command code
; d3.l: long word to send to the sidecart
; d4.l: long word to send to the sidecart
; d5.l: long word to send to the sidecart
; d6.w: number of bytes to write to the sidecart starting in a4 address
; a4: address of the buffer to write in the sidecart
; Output registers:
; d0: error code, 0 if no error
; d7: 16 bit checksum of the data written from address from a4 to a4 + d6, except on a 68030
; a4: next address in the computer memory to retrieve
; d1-d6 are modified. a0-a3 modified.
send_sync_write_command_to_sidecart:
    ifne SENDER_GUARD
    bsr cartridge_guard
    endif
    ; The random token is used to synchronize with the sidecart
    move.l RANDOM_TOKEN_SEED_ADDR, d2

    ifne COMMAND_SYNC_USE_DSKBUF == 1   ; Use the disk buffer to store the code
        move.l _dskbufp.w, a2
        move.l _dskbufp.w, a3
    else
        ifne COMMAND_SYNC_USE_DSKBUF == 2   ; Use the stack to store the code
            lea -(256)(sp), a2
            move.l a2, a3
        else
            ; No need to copy the code to the stack, we can use the ROM address
        endif
    endif

    ifne COMMAND_SYNC_USE_DSKBUF != 0   ; Copy the code for stack and disk buffer
        move.l #COMMAND_SYNC_WRITE_CODE_SIZE, d7
        lea _start_sync_write_code_in_stack, a1    ; a1 points to the start of the code in ROM
        lsr.w #1, d7
        subq #1, d7
_copy_sync_code_write:
        move.w (a1)+, (a2)+
        dbf d7, _copy_sync_code_write
        bsr clear_icache_after_copy
    endif

; Adjust the payload size to include the buffer
    and.l #$FFFF, d6                    ; Remove the upper word of the payload size. Only 65536 bytes are allowed
    moveq.l #16, d1                     ; We are going to send the data in d2.l (random token), d3.l, d4.l and d5.l. ALWAYS!!!!
    add.l d6, d1                        ; Add the number of bytes to write to the sidecart
    addq.l #1, d1                       ; Add one byte to the payload before rounding to the next word
    lsr.l #1, d1                        ; Round to the next word
    lsl.l #1, d1                        ; Multiply by 2 because we are sending two bytes each iteration

    ; a1 points to the addres of the token modified by the rp2040
    lea RANDOM_TOKEN_ADDR, a1

    ; For performance reasons, we will positive and negative index values to avoid some operations
    move.l #ROMCMD_START_ADDR, a0 ; Start address of the ROM3
    add.l #$8000, a0              ; Add 32Kb to the address to point to the middle of the ROM

     ; SEND HEADER WITH MAGIC NUMBER
    move.w #CMD_MAGIC_NUMBER, d7 ; Command header
    tst.b (a0, d7.w)             ; Command header

    ; Clean the CHECKSUM register in d7
    clr.l d7

    ; SEND COMMAND CODE
    add.w d0, d7                ; Add the payload size to the checksum
    tst.b (a0, d0.w)            ; Command code. d0 is a scratch register

    ; SEND PAYLOAD SIZE
    add.w d1, d7                ; Add the payload size to the checksum
    tst.b (a0, d1.w)

    ; SEND PAYLOAD LOW D2
    add.w d2, d7                ; Add the payload to the checksum
    tst.b (a0, d2.w)

    ; SEND PAYLOAD HIGH D2
    swap d2
    add.w d2, d7              ; Add the payload to the checksum
    tst.b (a0, d2.w)

    ; SEND PAYLOAD LOW D3
    add.w d3, d7              ; Add the payload to the checksum
    tst.b (a0, d3.w)

    ; SEND PAYLOAD HIGH D3
    swap d3
    add.w d3, d7              ; Add the payload to the checksum
    tst.b (a0, d3.w)

    ; SEND PAYLOAD LOW D4
    add.w d4, d7              ; Add the payload to the checksum
    tst.b (a0, d4.w)

    ; SEND PAYLOAD HIGH D4
    swap d4
    add.w d4, d7              ; Add the payload to the checksum
    tst.b (a0, d4.w)

    ; SEND PAYLOAD LOW D5
    add.w d5, d7              ; Add the payload to the checksum
    tst.b (a0, d5.w)

    ; SEND PAYLOAD HIGH D5
    swap d5
    add.w d5, d7              ; Add the payload to the checksum
    tst.b (a0, d5.w)

    ;
    ; SEND MEMORY BUFFER TO WRITE
    ;
    move.l d6, d5
    move.l d7, d6
    clr.l d7

    btst #0, d5             ; Test if number of bytes to copy is even or odd
    bne.s _write_to_sidecart_byteodd_loop
    addq.l #1, d5            ; Add one byte to the payload before rounding to the next word
    lsr.w #1, d5             ; Copy two bytes each iteration
    subq.w #1, d5            ; one less

    ; Test if the address in A4 is even or odd
    move.l a4, d4
    btst #0, d4
    beq.s _write_to_sidecart_even_loop
_write_to_sidecart_odd_loop:
    move.b  (a4)+, d3       ; Load the high byte
    lsl.w   #8, d3          ; Shift it to the high part of the word
    move.b  (a4)+, d3       ; Load the low byte
    tst.b (a0, d3.w)        ; Write the memory to the sidecart
    add.w d3, d7            ; Add the word to the checksum
    dbf d5, _write_to_sidecart_odd_loop
    bra.s _no_more_payload_write_stack

 _write_to_sidecart_even_loop:
    move.w (a4)+, d4          ; Load the word
    add.w d4, d7              ; Add the word to the checksum
    tst.b (a0, d4.w)          ; Write the memory to the sidecart
    dbf d5, _write_to_sidecart_even_loop
    bra.s _no_more_payload_write_stack

 _write_to_sidecart_byteodd_loop:
    addq.l #1, d5             ; Add one byte to the payload before rounding to the next word
    lsr.w #1, d5              ; Copy two bytes each iteration
    move.l a4, d4             ; Test if the address in A4 is even or odd
    btst #0, d4
    beq.s _write_to_sidecart_byteodd_odd_loop

    subq.w #1, d5
    beq.s _write_to_sidecart_byteodd_loop_tail
    subq.w #1, d5            ; one less
_write_to_sidecart_byteodd_even_loop_copy:
    move.b  (a4)+, d3       ; Load the high byte
    lsl.w   #8, d3          ; Shift it to the high part of the word
    move.b  (a4)+, d3       ; Load the low byte
    tst.b (a0, d3.w)        ; Write the memory to the sidecart
    add.w d3, d7            ; Add the word to the checksum
    dbf d5, _write_to_sidecart_byteodd_even_loop_copy
_write_to_sidecart_byteodd_loop_tail:
    move.b (a4)+, d4          ; Load the high byte
    lsl.w   #8, d4            ; Shift it to the high part of the word
    and.w #$FF00,d4           ; Mask the upper word
    add.w d4, d7              ; Add the word to the checksum
    tst.b (a0, d4.w)          ; Write the memory to the sidecart
    bra.s _no_more_payload_write_stack

_write_to_sidecart_byteodd_odd_loop:
    subq.w #1, d5
    beq.s _write_to_sidecart_byteodd_odd_loop_tail
    subq.w #1, d5            ; one less
_write_to_sidecart_byteodd_odd_loop_copy:
    move.w (a4)+, d4          ; Load the word
    add.w d4, d7              ; Add the word to the checksum
    tst.b (a0, d4.w)          ; Write the memory to the sidecart
    dbf d5, _write_to_sidecart_byteodd_odd_loop_copy
_write_to_sidecart_byteodd_odd_loop_tail:
    move.w (a4)+, d4          ; Load the word
    and.w #$FF00,d4           ; Mask the upper word
    add.w d4, d7              ; Add the word to the checksum
    tst.b (a0, d4.w)          ; Write the memory to the sidecart

_no_more_payload_write_stack:
    add.w d7, d6              ; Add the checksum parameters to the buffer 
    ; SEND CHECKSUM
    tst.b (a0, d6.w)
    ifne COMMAND_SYNC_USE_DSKBUF !=0 ; If we are copying the code, we have to jump there
        jmp (a3)                    ; Jump to the code in the stack
    endif
; This is the code that cannot run in ROM while waiting for the command to complete
_start_sync_write_code_in_stack:
    swap d2                                        ; D2 is the only register that is not used as a scratch register
    move.l #COMMAND_WRITE_TIMEOUT, d6              ; Most significant word is the inner loop, least significant word is the outer loop
    moveq #0, d0                                   ; Timeout
_start_sync_write_code_in_stack_loop:
    cmp.l (a1), d2                                 ; Compare the random number with the token
    bne.s _sync_write_token_not_ready
    cmp.l RANDOM_TOKEN_SEED_ADDR, d2               ; Seed must advance to prove a real response (see the read loop)
    bne.s _sync_write_token_found                  ; Token found, we can finish succesfully
_sync_write_token_not_ready:
    subq.l #1, d6                                  ; Decrement the inner loop
    bne.s _start_sync_write_code_in_stack_loop     ; If the inner loop is not finished, continue

    ; Sync token not found, timeout
    subq.l #1, d0                                  ; Timeout

_sync_write_token_found:
;    move.l #RANDOM_TOKEN_POST_WAIT, d6
;_postwait_write_me:
;    dbf d6, _postwait_write_me
;_no_wait_write_me:
    tst.w d0                            ; Z set exactly when d0 is 0 (see the read variant)
    rts                                 ; Return to the code

_end_sync_write_code_in_stack:
