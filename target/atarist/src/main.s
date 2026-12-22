; Firmware loader from cartridge
; (C) 2023-2025 by Diego Parrilla
; License: GPL v3

; Some technical info about the header format https://www.atari-forum.com/viewtopic.php?t=14086

; $FA0000 - CA_MAGIC. Magic number, always $abcdef42 for ROM cartridge. There is a special magic number for testing: $fa52235f.
; $FA0004 - CA_NEXT. Address of next program in cartridge, or 0 if no more.
; $FA0008 - CA_INIT. Address of optional init. routine. See below for details.
; $FA000C - CA_RUN. Address of program start. All optional inits are done before. This is required only if program runs under GEMDOS.
; $FA0010 - CA_TIME. File's time stamp. In GEMDOS format.
; $FA0012 - CA_DATE. File's date stamp. In GEMDOS format.
; $FA0014 - CA_SIZE. Lenght of app. in bytes. Not really used.
; $FA0018 - CA_NAME. DOS/TOS filename 8.3 format. Terminated with 0 .

; CA_INIT holds address of optional init. routine. Bits 24-31 aren't used for addressing, and ensure in which moment by system init prg. will be initialized and/or started. Bits have following meanings, 1 means execution:
; bit 24: Init. or start of cartridge SW after succesfull HW init. System variables and vectors are set, screen is set, Interrupts are disabled - level 7.
; bit 25: As by bit 24, but right after enabling interrupts on level 3. Before GEMDOS init.
; bit 26: System init is done until setting screen resolution. Otherwise as bit 24.
; bit 27: After GEMDOS init. Before booting from disks.
; bit 28: -
; bit 29: Program is desktop accessory - ACC .	 
; bit 30: TOS application .
; bit 31: TTP

SCREEN_SIZE			equ (-4096)	; Use the memory before the screen memory to store the copied code
COLS_HIGH			equ 20		; 16 bit columns in the ST
ROWS_HIGH			equ 200		; 200 rows in the ST
BYTES_ROW_HIGH		equ 80		; 80 bytes per row in the ST
PRE_RESET_WAIT		equ $FFFFF

; XBIOS Getrez results. The setup screen is drawn in ST low, ST medium and ST
; high. A TT's and a Falcon's own colour modes are switched to ST low while it
; is shown, and put back when the cartridge hands over.
REZ_ST_LOW			equ 0
REZ_ST_MEDIUM		equ 1
REZ_ST_HIGH			equ 2
REZ_FALCON			equ 3		; A Falcon mode that is not ST compatible (see below)
REZ_TT_HIGH			equ 6		; Mono monitor: it cannot show ST low

; The machine: the high word of the _MCH cookie, as detect_hw returns it
MCH_TT				equ 2
MCH_FALCON			equ 3

; A TT's internal speaker is switched off while the setup screen is shown, and
; put back as TOS had it when the cartridge hands over. Setting bit 6 of the
; YM's I/O port A switches it off; TOS leaves the bit clear, with the speaker
; on. Only on a TT: other machines use that bit for something else.
YM_PORT_A			equ 14		; YM register: I/O port A
YM_TT_SPEAKER_BIT	equ 6
YM_TT_SPEAKER_OFF	equ (1<<YM_TT_SPEAKER_BIT)

; If 1, the display will not use the framebuffer and will write directly to the
; display memory. This is useful to reduce the memory usage in the rp2040
; When not using the framebuffer, the endianness swap must be done in the atari ST
DISPLAY_BYPASS_FRAMEBUFFER 	equ 1

CMD_NOP				equ 0		; No operation command
CMD_RESET			equ 1		; Reset command
CMD_BOOT_GEM		equ 2		; Boot GEM command
CMD_TERMINAL		equ 3		; Terminal command
CMD_START			equ 4		; Hand control to the user firmware (USERFW)

_conterm			equ $484	; Conterm device number

; App commands for the terminal
APP_TERMINAL 				equ $0 ; The terminal app

; App terminal commands
APP_TERMINAL_START   		equ $0 ; Start terminal command
APP_TERMINAL_KEYSTROKE 		equ $1 ; Keystroke command

; The cartridge window's layout and the command channel, shared with every
; module that talks to the RP.
	include inc/sidecart_layout.s

	include inc/sidecart_macros.s
	include inc/tos.s



; Macros
; XBIOS Vsync wait
vsync_wait          macro
					move.w #37,-(sp)
					trap #14
					addq.l #2,sp
                    endm    

; XBIOS GetRez
; Return the current screen resolution in D0
get_rez				macro
					move.w #4,-(sp)
					trap #14
					addq.l #2,sp
					endm

; XBIOS Get Screen Base
; Return the screen memory address in D0
get_screen_base		macro
					move.w #2,-(sp)
					trap #14
					addq.l #2,sp
					endm

; XBIOS Setscreen, resolution only: both screen addresses stay as they are.
; \1 is the resolution, \2 the Falcon mode, read only when \1 is 3.
set_rez				macro
					move.w \2,-(sp)			; Falcon mode
					move.w \1,-(sp)			; Resolution
					move.l #-1,-(sp)		; Physical screen unchanged
					move.l #-1,-(sp)		; Logical screen unchanged
					move.w #5,-(sp)
					trap #14
					lea 14(sp),sp
					endm

; XBIOS VsetMode(-1), Falcon only
; Return the current video mode in D0
get_falcon_mode		macro
					move.w #-1,-(sp)
					move.w #88,-(sp)
					trap #14
					addq.l #4,sp
					endm

; XBIOS Giaccess, read
; Return YM register \1 in D0
read_ym				macro
					move.w \1,-(sp)			; Register number, bit 7 clear: read
					clr.w -(sp)				; Data, unused for a read
					move.w #28,-(sp)
					trap #14
					addq.l #6,sp
					endm

; XBIOS Offgibit and Ongibit: AND or OR YM port A with \1, interrupts masked
port_a_and			macro
					move.w \1,-(sp)
					move.w #29,-(sp)
					trap #14
					addq.l #4,sp
					endm

port_a_or			macro
					move.w \1,-(sp)
					move.w #30,-(sp)
					trap #14
					addq.l #4,sp
					endm

; Check the left or right shift key. If pressed, exit.
check_shift_keys	macro
					move.w #-1, -(sp)			; Read all key status
					move.w #$b, -(sp)			; BIOS Get shift key status
					trap #13
					addq.l #4,sp

					btst #1,d0					; Left shift skip and boot GEM
					bne boot_gem

					btst #0,d0					; Right shift skip and boot GEM
					bne boot_gem

					endm

; Check the keys pressed
check_keys			macro

					gemdos	Cconis,2		; Check if a key is pressed
					tst.l d0
					beq .\@no_key

					gemdos	Cnecin,2		; Read the key pressed

					cmp.b #27, d0		; Check if the key is ESC
					beq .\@esc_key	; If it is, send terminal command

					move.l d0, d3
					send_sync APP_TERMINAL_KEYSTROKE, 4

					bra .\@no_key
.\@esc_key:
					send_sync APP_TERMINAL_START, 0

.\@no_key:

					endm

; The Mega STE's setting as megaste_take found it, and its word off the stack.
; This runs from the copy in RAM: nothing PC-relative outside it.
megaste_hand_back	macro
					tst.b (sp)
					beq.s .\@megaste_none
					move.b 1(sp), MEGASTE_SPEED_CACHE_REG.w
.\@megaste_none:
					addq.l #2, sp
					endm

check_commands		macro
					move.l CMD_MAGIC_SENTINEL_ADDR, d6	; Store in the D6 register the remote command value
					cmp.l #CMD_TERMINAL, d6		; Check if the command is a terminal command
					bne.s .\@check_reset

					; Check the keys for the terminal emulation
					check_keys
					bra .\@bypass
.\@check_reset:
					cmp.l #CMD_RESET, d6		; Check if the command is a reset
					beq .reset					; If it is, reset the computer
					cmp.l #CMD_BOOT_GEM, d6		; Check if the command is to boot GEM
					beq boot_gem				; If it is, boot GEM
					cmp.l #CMD_START, d6		; Check if the command hands over to USERFW
					beq rom_function			; If it is, jump to the user firmware dispatcher

					; If we are here, the command is a NOP
					; If the command is a NOP, check the shift keys to bypass the command
					; check_shift_keys
					check_keys
.\@bypass:
					endm

	section

;Rom cartridge
; The cartridge image (header + code below) MUST fit in
; CARTRIDGE_CODE_SIZE = $2000 (8 KB). The hard limit is enforced by
; target/atarist/build.sh after vlink emits BOOT.BIN; any direct vasm /
; vlink invocation that bypasses the build script is unchecked, so keep
; an eye on BOOT.BIN's size when iterating outside ./build.sh.

	org ROM4_ADDR

	dc.l $abcdef42 					; magic number
first:
;	dc.l second
	dc.l 0
	dc.l $08000000 + pre_auto		; After GEMDOS init (before booting from disks)
	dc.l 0
	dc.w GEMDOS_TIME 				;time
	dc.w GEMDOS_DATE 				;date
	dc.l end_pre_auto - pre_auto
	dc.b "TERM",0
    even

pre_auto:
; On a Mega STE, the cache off until the cartridge hands over: the setup menu
; talks to the cartridge all along, and with the cache on its commands never
; reach the RP. The speed stays the user's. The word under the return address
; keeps the setting (megaste_take, megaste_hand_back).
	clr.w -(sp)
	bsr megaste_take

; Relocate the content of the cartridge ROM to the RAM

; Get the screen memory address to display
	get_screen_base
	move.l d0, a2

	lea SCREEN_SIZE(a2), a2		; Move to the work area just after the screen memory
	move.l a2, a3				; Save the relocation destination address in A3
	; Copy the code out of the ROM to avoid unstable behavior
    move.l #end_rom_code - start_rom_code, d6
    lea start_rom_code, a1    ; a1 points to the start of the code in ROM
    lsr.w #2, d6
    subq #1, d6
.copy_rom_code:
    move.l (a1)+, (a2)+
    dbf d6, .copy_rom_code
	jmp (a3)

; The word the caller pushed takes a flag and the Mega STE's speed and cache
; register, and the cache is turned off; the speed stays. Nothing has written
; the machine type into the shared variables yet, so the cookie says.
megaste_take:
	move.l _p_cookies.w, d0
	beq.s .megaste_take_done
	move.l d0, a0
.megaste_take_next:
	move.l (a0)+, d0
	beq.s .megaste_take_done
	cmp.l #'_MCH', d0
	beq.s .megaste_take_mch
	addq.w #4, a0
	bra.s .megaste_take_next
.megaste_take_mch:
	cmp.l #COOKIE_JAR_MEGASTE, (a0)
	bne.s .megaste_take_done
	st 4(sp)							; a setting to put back
	move.b MEGASTE_SPEED_CACHE_REG.w, 5(sp)
	bclr #0, MEGASTE_SPEED_CACHE_REG.w
.megaste_take_done:
	rts

start_rom_code:
; We assume the screen memory address is in D0 after the get_screen_base call
	move.l d0, a6				; Save the screen memory address in A6

; Tell the RP the ST has booted, so it starts this session fresh, and then
; which machine and TOS this is, in shared variables 0 and 1. The senders'
; Mega STE and 68030 checks read the machine from there. Both wait until the
; RP answers; the senders keep a6.
.hello:
	send_sync CMD_ST_HELLO, 0
	bne.s .hello
	bsr detect_hw
	swap d0
	move.w d0, d5				; The machine. d5, a4 and a5 survive the sends and the TOS calls
	bsr get_tos_version

; Enable bconin to return shift key status
	or.b #%1000, _conterm.w

; Get the resolution of the screen
	get_rez
	move.w d0, d3				; Keep it: d3 survives the TOS calls

; On a Falcon, Getrez only describes the ST compatible modes: in 640x480 in 16
; colours it says ST high. Any other Falcon mode counts as REZ_FALCON, and the
; exact mode is kept in a4 to put it back.
	cmp.w #MCH_FALCON, d5
	bne.s .rez_known
	get_falcon_mode
	move.w d0, a4				; Remember the Falcon mode
	btst #7, d0					; An ST compatible mode: Getrez is right
	bne.s .rez_known
	moveq #REZ_FALCON, d3
.rez_known:

; On a TT, switch the internal speaker off. d5 keeps port A as TOS left it, to
; put the speaker back (tt_falcon_hand_back); on any other machine its bit 6
; is set, as if TOS had the speaker off: nothing to put back.
	cmp.w #MCH_TT, d5
	sne d5
	bne.s .speaker_done
	read_ym #YM_PORT_A
	move.b d0, d5				; Port A as TOS left it
	port_a_or #YM_TT_SPEAKER_OFF
.speaker_done:

	move.w #-1, a5				; Resolution to put back: none yet
	cmp.w #REZ_ST_HIGH, d3		; Check if the resolution is 640x400 (high resolution)
	beq .print_loop_high		; If it is, print the message in high resolution
	cmp.w #REZ_ST_MEDIUM, d3	; ST low and ST medium are drawn as they are
	bls.s .print_loop_low
	cmp.w #REZ_TT_HIGH, d3		; TT high is left alone: its mono monitor cannot show ST low
	beq.s .print_loop_low

; Any other resolution (TT medium, TT low, a Falcon mode) is switched to ST low
	move.w d3, a5				; Remember the resolution
	set_rez #REZ_ST_LOW, #0

.print_loop_low:
	vsync_wait

; We must move from the cartridge ROM to the screen memory to display the messages
	move.l a6, a0				; Set the screen memory address in a0
	move.l #FRAMEBUFFER_ADDR, a1			; Set the cartridge ROM address in a1
	move.l #((FRAMEBUFFER_SIZE / 2) -1), d0			; Set the number of words to copy
.copy_screen_low:
	move.w (a1)+ , d1			; Copy a word from the cartridge ROM
	ifne DISPLAY_BYPASS_FRAMEBUFFER == 1
	rol.w #8, d1				; swap high and low bytes
	endif
	move.w d1, d2				; Copy the word to d2
	swap d2						; Swap the bytes
	move.w d1, d2				; Copy the word to d2
	move.l d2, (a0)+			; Copy the word to the screen memory
	move.l d2, (a0)+			; Copy the word to the screen memory
	dbf d0, .copy_screen_low    ; Loop until all the message is copied

; Check the different commands and the keyboard
	check_commands

	bra .print_loop_low		; Continue printing the message

.print_loop_high:
	vsync_wait

; We must move from the cartridge ROM to the screen memory to display the messages
	move.l a6, a1				; Set the screen memory address in a1
	move.l a6, a2
	lea BYTES_ROW_HIGH(a2), a2	; Move to the next line in the screen
	move.l #FRAMEBUFFER_ADDR, a0		; Set the cartridge ROM address in a0
	move.l #TRANSTABLE, a3		; Set the translation table in a3
	move.l #(ROWS_HIGH -1), d0	; Set the number of rows to copy - 1
.copy_screen_row_high:
	move.l #(COLS_HIGH -1), d1	; Set the number of columns to copy - 1 
.copy_screen_col_high:
	move.w (a0)+ , d2			; Copy a word from the cartridge ROM

	ifne DISPLAY_BYPASS_FRAMEBUFFER == 1
	rol.w #8, d2				; swap high and low bytes
	endif

	move.w d2, d3				; Copy the word to d3
	and.w #$FF00, d3			; Mask the high byte
	lsr.w #7, d3				; Shift the high byte 7 bits to the right
	move.w (a3, d3.w), d4		; Translate the high byte
	swap d4						; Swap the words

	and.w #$00FF, d2			; Mask the low byte
	add.w d2, d2				; Double the low byte
	move.w (a3, d2.w), d4		; Translate the low byte

	move.l d4, (a1)+			; Copy the word to the screen memory
	move.l d4, (a2)+			; Copy the word to the screen memory

	dbf d1, .copy_screen_col_high   ; Loop until all the message is copied

	lea BYTES_ROW_HIGH(a1), a1	; Move to the next line in the screen
	lea BYTES_ROW_HIGH(a2), a2	; Move to the next line in the screen

	dbf d0, .copy_screen_row_high   ; Loop until all the message is copied

; Check the different commands and the keyboard
	check_commands

	bra .print_loop_high		; Continue printing the message
	
.reset:
    move.l #PRE_RESET_WAIT, d6
.wait_me:
    subq.l #1, d6           ; Decrement the outer loop
    bne.s .wait_me          ; Wait for the timeout

	clr.l $420.w			; Invalidate memory system variables
	clr.l $43A.w
	clr.l $51A.w
	move.l $4.w, a0			; Now we can safely jump to the reset vector
	jmp (a0)
	nop

boot_gem:
	; If we get here, continue loading GEM
	bsr tt_falcon_hand_back
	megaste_hand_back
    rts

; Dispatcher for the user firmware module. Reached on CMD_START via the
; sentinel poll in check_commands. The cartridge image places userfw.s
; at offset $0800 (USERFW = $FA0800) through target/atarist/src/userfw.ld;
; main.s simply hands control over with a one-way jmp. Apps that want
; to chain multiple modules can change this to a sequence of jsr / jmp
; the same way md-drives-emulator's rom_function dispatches into
; GEMDRIVE/FLOPPYEMUL/ACSIEMUL/RTCEMUL.
rom_function:
	; The user firmware's rts goes back to TOS, so the Mega STE's word comes
	; off the stack first and the user's cache setting is back. Code there
	; that talks to the cartridge turns the cache off around each send
	; (megaste_cache_off / megaste_cache_back in inc/sidecart_macros.s).
	; The TT's speaker and the resolution go back as TOS had them too.
	bsr tt_falcon_hand_back
	megaste_hand_back
    jmp USERFW

; The TT's speaker back on if TOS had it on (d5), and the resolution TOS
; started in if the screen was switched to ST low (a5, and a4 on a Falcon).
tt_falcon_hand_back:
	btst #YM_TT_SPEAKER_BIT, d5
	bne.s .speaker_as_it_was
	port_a_and #~YM_TT_SPEAKER_OFF&$FF
.speaker_as_it_was:
	cmpa.w #-1, a5
	beq.s .rez_as_it_was
	set_rez a5, a4
.rez_as_it_was:
	rts

; Shared functions included at the end of the file
; Don't forget to include the macros for the shared functions at the top of file
    include "inc/sidecart_functions.s"

; The NOP tail. The senders' wait loop must never be the last code of a module:
; firmware.py strips trailing zero bytes from the image, the RP copies only
; that many words into the cartridge window, and both the write sender (its
; code size includes 4 bytes past the loop) and the 68000's prefetch read past
; the loop's last word. Every module that includes sidecart_functions.s ends
; like this.
	even
	nop
	nop
	nop
	nop
	nop
	nop
	nop
	nop
main_end:

end_rom_code:
end_pre_auto:
	even
	dc.l 0