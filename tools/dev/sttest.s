; ST-side tests of the ST to RP command path, run by tools/dev/st_harness.py.
;
; Assembled in place of userfw.s, in a temporary copy of the tree, and started
; as [F]irmware is. Every result goes into the shared variables, which a release
; build has too and the probe can read. Ends by rebooting the ST, which comes
; back to the setup menu once the sentinel is NOP again.
;
; Runs from cartridge ROM at $FA0800, so everything is PC-relative.
; Set by the harness, in front of this file: STTEST_OVERSIZE 1 also sends an
; oversize frame (T5), STTEST_LONG 1 also runs the long burst (T6), and on a
; Mega STE STTEST_MSTE sets the speed and cache for the run (bit 1 16 MHz,
; bit 0 the cache; -1 leaves them as they are). On a 68030 STTEST_NOMARK 1 clears
; TOS's "cache inhibit" mark of the cartridge for the run (T7), and SENDER_GUARD 0
; sends without the senders' protection, as a control: nothing may arrive then.

    include inc/sidecart_layout.s
    include inc/sidecart_macros.s
    include inc/tos.s

_hz_200                 equ $4ba        ; 200 Hz system timer
_sysbase                equ $4f2        ; the OS header
_longframe              equ $59e        ; 0 on a 68000

SMALL_N                 equ 100         ; commands in the small-command burst
BIG_N                   equ 10          ; 1 KB commands in the big-command burst
LONG_N                  equ 3000        ; 1 KB commands in the long burst (T6)

; Result \1 with its values d3, d4 and d5 -> four shared variables, from the one
; that REPORTS in st_harness.py gives it: \2 is its place there.
REPORT      macro
            move.w #\1, d0
            moveq #FIRST_RESULT_VARIABLE+4*\2, d1
            bsr report
            endm

FIRST_RESULT_VARIABLE   equ 2   ; 0 and 1 are the machine and the TOS

    section text

sttest:
; T0: what the cartridge handed over: the top of the stack must be the return
; address into TOS (whatever main.s pushed has been taken off), and the machine.
; On a Mega STE, d5 takes the speed and cache register as handed over, which
; must be the user's setting (main.s puts it back before jmp USERFW). Then the
; run's setting, as a user would choose it, and like any user firmware the
; cache goes off for the sends (with it on they never reach the RP) and comes
; back before the reboot.
    move.l (sp), d3
    move.l sp, d4
    moveq #0, d5
    cmp.l #COOKIE_JAR_MEGASTE, HARDWARE_TYPE_ADDR
    bne.s .handover_taken
    move.b MEGASTE_SPEED_CACHE_REG.w, d5
    ifge STTEST_MSTE
    bclr #0, MEGASTE_SPEED_CACHE_REG.w  ; the speed first: 8 MHz with the cache is no mode
    ifne STTEST_MSTE&2
    bset #1, MEGASTE_SPEED_CACHE_REG.w
    else
    bclr #1, MEGASTE_SPEED_CACHE_REG.w
    endif
    ifne STTEST_MSTE&1
    bset #0, MEGASTE_SPEED_CACHE_REG.w
    endif
    endif
.handover_taken:
    clr.w -(sp)                         ; the run's setting, kept by megaste_cache_off
    megaste_cache_off (sp)
    REPORT $7F10, 0
    move.l #'_MCH', d1
    bsr find_cookie
    move.l _sysbase.w, a0
    moveq #0, d4
    move.w 2(a0), d4                    ; TOS version
    moveq #0, d5
    move.w _longframe.w, d5
    REPORT $7F00, 1

    ifne STTEST_NOMARK
; T7: the cartridge without its "cache inhibit" mark, and the data cache off. Never
; with it on: the mark covers the hardware registers too, and a Falcon hung. TOS
; builds its table again at the reset that ends the run.
    bsr page_mark
    move.l a0, d4
    moveq #0, d5
    REPORT $7F11, 2                        ; the descriptor before, and its address
    bsr page_mark
    move.l a0, d0
    beq.s .no_mark
    dc.w $4e7a, $0002                   ; movec cacr, d0
    and.l #$FFFFCEFF, d0                ; the data cache off
    or.w #$0800, d0                     ; and emptied
    dc.w $4e7b, $0002                   ; movec d0, cacr
    and.l #$FFFFFFBF, d3
    move.l d3, (a0)
    dc.w $f000, $2400                   ; pflusha
.no_mark:
    endif

; T1: the flags each sender returns with, straight after the call
    move.w #$7F01, d0
    moveq #0, d1
    bsr send_sync_command_to_sidecart
    move.w sr, d6                       ; nothing between the call and this
    move.l d0, d3
    moveq #0, d4
    move.w d6, d4
    moveq #0, d5
    REPORT $7F02, 3

    move.w #$7F03, d0
    moveq #0, d3
    moveq #0, d4
    moveq #0, d5
    moveq #16, d6
    lea sttest(pc), a4
    bsr send_sync_write_command_to_sidecart
    move.w sr, d6
    move.l d0, d3
    moveq #0, d4
    move.w d6, d4
    moveq #0, d5
    REPORT $7F04, 4

; T2: which of d1-d7/a0-a4 each send macro changes (bit 0 = d1 ... bit 6 = d7,
; bit 7 = a0 ... bit 11 = a4)
    movem.l fill_values(pc), d1-d7/a0-a4
    movem.l d1-d7/a0-a4, -(sp)          ; before
    send_sync $7F05, 0
    movem.l d1-d7/a0-a4, -(sp)          ; after
    bsr diff_mask
    lea 96(sp), sp
    move.l d3, -(sp)                    ; send_sync's mask

    movem.l fill_values(pc), d1-d7/a0-a4
    lea sttest(pc), a4                  ; the write sender reads through a4
    movem.l d1-d7/a0-a4, -(sp)
    send_write_sync $7F06, 16
    movem.l d1-d7/a0-a4, -(sp)
    bsr diff_mask
    lea 96(sp), sp
    move.l d3, d4                       ; send_write_sync's mask
    move.l (sp)+, d3
    moveq #0, d5
    REPORT $7F07, 5

; T3: SMALL_N commands with a 4-byte payload, timed in 5 ms ticks
    move.l _hz_200.w, d2
    moveq #0, d4                        ; failures (all retries used up)
    move.w #SMALL_N-1, d5
.small:
    move.l d5, d3
    send_sync $7F08, 4
    tst.w d0
    beq.s .small_ok
    addq.l #1, d4
.small_ok:
    dbf d5, .small
    move.l _hz_200.w, d3
    sub.l d2, d3
    move.l #SMALL_N, d5
    REPORT $7F09, 6

; T4: BIG_N commands with a 1 KB payload, timed in 5 ms ticks
    lea sttest(pc), a4
    move.l _hz_200.w, d2
    moveq #0, d4
    move.w #BIG_N-1, d5
.big:
    move.l d5, d3
    send_write_sync $7F0A, 1024
    tst.w d0
    beq.s .big_ok
    addq.l #1, d4
.big_ok:
    dbf d5, .big
    move.l _hz_200.w, d3
    sub.l d2, d3
    move.l #BIG_N, d5
    REPORT $7F0B, 7

    ifne STTEST_LONG
; T6: a long burst of 1 KB commands (about 7 s), for a forced stall on the RP
; side while it runs; d3 = elapsed 5 ms ticks, d4 = failures, d5 = count
    lea sttest(pc), a4
    move.l _hz_200.w, d2
    moveq #0, d4
    move.w #LONG_N-1, d5
.long:
    move.l d5, d3
    send_write_sync $7F0F, 1024
    tst.w d0
    beq.s .long_ok
    addq.l #1, d4
.long_ok:
    dbf d5, .long
    move.l _hz_200.w, d3
    sub.l d2, d3
    move.l #LONG_N, d5
    REPORT $7F1F, 8
    endif

    ifne STTEST_OVERSIZE
; T5: a frame whose payload size is far past the RP's buffer, then 6000 bytes
; of payload, then an ordinary command: is it still answered?
    move.l #ROMCMD_START_ADDR, a0
    add.l #$8000, a0
    move.w #CMD_MAGIC_NUMBER, d0
    tst.b (a0, d0.w)
    move.w #$7F0C, d0
    tst.b (a0, d0.w)
    move.w #$FFF0, d0
    tst.b (a0, d0.w)
    move.w #3000-1, d1
.flood:
    move.w d1, d0
    tst.b (a0, d0.w)
    dbf d1, .flood
    send_sync $7F0D, 0
    move.l d0, d3                       ; 0: answered
    moveq #0, d4
    moveq #0, d5
    REPORT $7F0E, 9
    endif

    ifne STTEST_NOMARK
    bsr page_mark                       ; still clear after every test
    move.l a0, d4
    moveq #0, d5
    REPORT $7F12, 10
    endif

; Done. Give the harness time to look, then reboot the ST as main.s does.
    move.l #$600D, d3
    moveq #0, d4
    move.b (sp), d4                     ; the run's Mega STE setting
    moveq #0, d5
    REPORT $7F7F, 11
    megaste_cache_back (sp)
    addq.l #2, sp
    move.l _hz_200.w, d0
    add.l #200, d0                      ; one second
.linger:
    cmp.l _hz_200.w, d0
    bhi.s .linger
    clr.l $420.w
    clr.l $43A.w
    clr.l $51A.w
    move.l $4.w, a0
    jmp (a0)

; The result's number goes last: when it is there, so are its values. Keeps d1-d6.
report:
    movem.l d1-d6, -(sp)
    moveq #0, d6
    move.w d0, d6
    move.l d4, d2
    move.l d3, d4
    move.l d1, d3
    addq.l #1, d3
    send_sync CMD_SET_SHARED_VAR, 8
    addq.l #1, d3
    move.l d2, d4
    send_sync CMD_SET_SHARED_VAR, 8
    addq.l #1, d3
    move.l d5, d4
    send_sync CMD_SET_SHARED_VAR, 8
    move.l d1, d3
    move.l d6, d4
    send_sync CMD_SET_SHARED_VAR, 8
    movem.l (sp)+, d1-d6
    rts

; d3 = the value of the cookie whose name is in d1, or 0. Changes d0 and a0.
find_cookie:
    moveq #0, d3
    move.l _p_cookies.w, d0
    beq.s .find_cookie_done
    move.l d0, a0
.find_cookie_next:
    move.l (a0)+, d0
    beq.s .find_cookie_done
    cmp.l d1, d0
    beq.s .find_cookie_found
    addq.w #4, a0
    bra.s .find_cookie_next
.find_cookie_found:
    move.l (a0), d3
.find_cookie_done:
    rts

    ifne STTEST_NOMARK
; The MMU's descriptor for the cartridge in d3, and its address in a0; both 0 when
; this is not a 68030, its MMU is off or that is no page descriptor. Bit 6 is the mark.
page_mark:
    move.l #'_CPU', d1
    bsr find_cookie
    cmp.l #30, d3
    bne.s .page_mark_none
    subq.l #4, sp
    move.l sp, a0
    dc.w $f010, $4200                   ; pmove tc, (a0)
    move.l (sp)+, d0
    bpl.s .page_mark_none               ; the MMU is off
    lea $FBFF00, a1
    suba.l a0, a0
    dc.w $f011, $9f15                   ; ptestr #5, (a1), #7, a0
    move.l a0, d0
    beq.s .page_mark_none
    move.l (a0), d3
    moveq #3, d0
    and.w d3, d0
    subq.w #1, d0
    beq.s .page_mark_done
.page_mark_none:
    moveq #0, d3
    suba.l a0, a0
.page_mark_done:
    rts
    endif

; d3 = bit n set when register n differs between the snapshot at 4(sp)
; (after) and the one at 52(sp) (before). Order: d1-d7, a0-a4.
diff_mask:
    lea 4(sp), a0
    lea 52(sp), a1
    moveq #0, d3
    moveq #0, d1
    moveq #11, d0
.diff_next:
    cmpm.l (a0)+, (a1)+
    beq.s .diff_same
    bset d1, d3
.diff_same:
    addq.w #1, d1
    dbf d0, .diff_next
    rts

fill_values:
    dc.l $11111111, $22222222, $33333333, $44444444, $55555555, $66666666, $77777777
    dc.l $A0A0A0A0, $A1A1A1A1, $A2A2A2A2, $A3A3A3A3, $A4A4A4A4

    include "inc/sidecart_functions.s"

    even
    nop
    nop
    nop
    nop
    nop
    nop
    nop
    nop
sttest_end:
