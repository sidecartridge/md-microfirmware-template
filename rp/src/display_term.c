/**
 * File: display_term.c
 * Author: Diego Parrilla Santamaría
 * Date: January 2025, February 2026
 * Copyright: 2025-2026 - GOODDATA LABS SL
 * Description: Terminal display functions.
 */

#include "display_term.h"

#include "display.h"

static uint8_t maxCol = DISPLAY_TILES_WIDTH;
static uint8_t maxRow = DISPLAY_TILES_HEIGHT;

// Static assert to ensure buffer size fits within uint32_t
_Static_assert(DISPLAY_BUFFER_SIZE <= UINT32_MAX,
               "Buffer size exceeds allowed limits");

void display_termChar(const uint8_t col, const uint8_t row, const char chr) {
  if ((col >= maxCol) || (row >= maxRow)) {
    return;
  }

  u8g2_DrawGlyph(
      display_getU8g2Ref(), col * DISPLAY_TERM_CHAR_WIDTH,
      (DISPLAY_TERM_FIRST_ROW_OFFSET + row) * DISPLAY_TERM_CHAR_HEIGHT, chr);
}

void display_termCursor(const uint8_t col, const uint8_t row) {
  if ((col >= maxCol) || (row >= maxRow)) {
    return;
  }

  // Cursor row offset is intentionally distinct from glyph row offset.
  u8g2_DrawBox(display_getU8g2Ref(), col * DISPLAY_TERM_CHAR_WIDTH,
               (DISPLAY_TERM_CURSOR_ROW_OFFSET + row) * DISPLAY_TERM_CHAR_HEIGHT,
               DISPLAY_TERM_CHAR_WIDTH,
               DISPLAY_TERM_CHAR_HEIGHT);
}

void display_termStart(const uint8_t numCol, const uint8_t numRow) {
  // Initialize the u8g2 library for a custom buffer
  display_setupU8g2();

  // // Clear the buffer first
  u8g2_ClearBuffer(display_getU8g2Ref());

  // Set the flag to NOT-RESET the computer
  SEND_COMMAND_TO_DISPLAY(DISPLAY_COMMAND_NOP);

  display_refresh();

  // Set the max column and row
  maxCol = numCol;
  maxRow = numRow;

  DPRINTF("Created the term display\n");
}

void display_termRefresh() {
  // Refresh the display
  display_refresh();
}

void display_termClear() {
  // Clear the buffer
  u8g2_ClearBuffer(display_getU8g2Ref());
  u8g2_SetFont(display_getU8g2Ref(), u8g2_font_amstrad_cpc_extended_8f);
}

void display_termQuestion(const char *question, const char *keys) {
  // Whole characters, so that it cuts none of the text around it in half.
  enum {
    BOX_X = 5 * DISPLAY_TERM_CHAR_WIDTH,
    BOX_Y = 7 * DISPLAY_TERM_CHAR_HEIGHT,
    BOX_WIDTH = 30 * DISPLAY_TERM_CHAR_WIDTH,
    BOX_HEIGHT = 6 * DISPLAY_TERM_CHAR_HEIGHT,
    QUESTION_BASELINE = BOX_Y + 20,
    KEYS_BASELINE = BOX_Y + 36
  };
  u8g2_t *u8g2 = display_getU8g2Ref();
  u8g2_SetDrawColor(u8g2, 0);
  u8g2_DrawBox(u8g2, BOX_X, BOX_Y, BOX_WIDTH, BOX_HEIGHT);
  u8g2_SetDrawColor(u8g2, 1);
  // A dotted frame
  for (int x = BOX_X; x < BOX_X + BOX_WIDTH; x += 2) {
    u8g2_DrawPixel(u8g2, x, BOX_Y);
    u8g2_DrawPixel(u8g2, x, BOX_Y + BOX_HEIGHT - 1);
  }
  for (int y = BOX_Y; y < BOX_Y + BOX_HEIGHT; y += 2) {
    u8g2_DrawPixel(u8g2, BOX_X, y);
    u8g2_DrawPixel(u8g2, BOX_X + BOX_WIDTH - 1, y);
  }
  u8g2_DrawStr(u8g2, BOX_X + (BOX_WIDTH - u8g2_GetStrWidth(u8g2, question)) / 2,
               QUESTION_BASELINE, question);
  u8g2_DrawStr(u8g2, BOX_X + (BOX_WIDTH - u8g2_GetStrWidth(u8g2, keys)) / 2,
               KEYS_BASELINE, keys);
  display_refresh();
}
