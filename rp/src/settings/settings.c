/**
 * @file settings.c
 */

#include "settings.h"

/*
 * -----------
 * STATIC HELPER FUNCTIONS
 * -----------
 */

/**
 * @brief Verify the format of a given key (uppercase, numbers, or '_').
 */
static int checkKeyFormat(const char key[SETTINGS_MAX_KEY_LENGTH]) {
  // What flash holds after the last entry may have no terminator
  const size_t length = strnlen(key, SETTINGS_MAX_KEY_LENGTH);

  // Check if the key is empty
  if (length == 0) {
    DPRINTF("Error: Key is empty.\n");
    return -1;  // Invalid key format
  }

  // Loop through each character in the key
  for (size_t i = 0; i < length; i++) {
    char chr = key[i];

    // Check if the character is not an uppercase letter, digit or underscore
    if (!isupper(chr) && !isdigit(chr) && chr != '_') {
      DPRINTF(
          "Error: Invalid character '%c' in key '%.*s'. "
          "Only uppercase letters, numbers, and '_' are allowed.\n",
          chr, (int)length, key);
      return -1;  // Invalid key format
    }
  }

  return 0;  // Valid key format
}

/**
 * @brief Verify that the type is one of the known types.
 */
static int checkTypeFormat(SettingsDataType type) {
  if (type != SETTINGS_TYPE_INT && type != SETTINGS_TYPE_STRING &&
      type != SETTINGS_TYPE_BOOL) {
    DPRINTF("Error: Invalid type format.\n");
    return -1;
  }
  return 0;
}

/**
 * @brief Load the default entries into memory as the initial config.
 *
 * Populates the context's configData with the entries that pass validation.
 */
static void settingsLoadDefaultEntries(SettingsContext *ctx,
                                       const SettingsConfigEntry *entries,
                                       uint16_t numEntries) {
  // Start with zero count
  ctx->configData.count = 0;

  for (uint16_t i = 0; i < numEntries; i++) {
    if (entries[i].key[0] == '\0' || strlen(entries[i].key) == 0) {
      // If we hit an empty key, we consider it the end of the default list
      break;
    }

    if (checkTypeFormat(entries[i].dataType) != 0) {
      DPRINTF("WARNING: Invalid type format for key %s.\n", entries[i].key);
    } else if (checkKeyFormat(entries[i].key) != 0) {
      DPRINTF("WARNING: Invalid key format for key %s.\n", entries[i].key);
    } else {
      // Warn if the key is longer than the limit (should be truncated anyway)
      if (strlen(entries[i].key) > (SETTINGS_MAX_KEY_LENGTH - 1)) {
        DPRINTF(
            "WARNING: SETTINGS_MAX_KEY_LENGTH is %d but key %s "
            "is %zu characters long.\n",
            SETTINGS_MAX_KEY_LENGTH, entries[i].key, strlen(entries[i].key));
      }

      // Copy the entry
      SettingsConfigEntry tmpEntry = entries[i];
      ctx->configData.entries[ctx->configData.count] = tmpEntry;
      ctx->configData.count++;
    }
  }

  if (ctx->configData.count != numEntries) {
    DPRINTF(
        "WARNING: Mismatch between the number of default entries (%d) "
        "and the number of entries loaded (%zu).\n",
        numEntries, ctx->configData.count);
  } else {
    DPRINTF("Loaded %zu default entries.\n", ctx->configData.count);
  }
}

/**
 * @brief Load all entries from FLASH if valid, otherwise use default entries.
 */
static int settingsLoadAllEntries(SettingsContext *ctx,
                                  const SettingsConfigEntry *entries,
                                  uint16_t numEntries, uint16_t maxEntries) {
  uint8_t *currentAddress = (uint8_t *)(ctx->flashSettingsOffset + XIP_BASE);

  // Avoid overflows
  if (numEntries > maxEntries) {
    DPRINTF(
        "Warning: Number of entries (%d) exceeds the maximum allowed (%d). "
        "Fixing.\n",
        numEntries, maxEntries);
    numEntries = maxEntries;
  }

  // First, load default entries
  settingsLoadDefaultEntries(ctx, entries, numEntries);

  // The magic value is stored as a string in the first "entry",
  // i.e. at offset = first entry's value field. By design, your code
  // placed it in the first entry's value, which is:
  //    offset ( 0 ) => start of first entry
  //    offset (30) => key
  //    offset (34) => dataType
  //    offset (35) => value
  // But let's keep it consistent with your original approach:
  // We'll read the magic as if it is in the memory after we've read it from
  // flash.

  // The code below copies the entire set of entries from flash in a loop,
  // but first we check the magic.
  // We'll read from flash to see what was stored.

  // Actually read the magic from the stored data
  // The original code:
  //   magicAddress = currentAddress + SETTINGS_MAX_KEY_LENGTH +
  //   sizeof(SettingsDataType)

  const uint8_t *magicAddress =
      (const uint8_t *)(currentAddress + SETTINGS_MAX_KEY_LENGTH +
                        sizeof(SettingsDataType));

  char magicChar[SETTINGS_MAX_VALUE_LENGTH] = {0};
  for (size_t i = 0; i < SETTINGS_MAX_VALUE_LENGTH; i++) {
    if (magicAddress[i] == '\0') {
      break;
    }
    magicChar[i] = magicAddress[i];
  }
  uint32_t storedMagic = (uint32_t)strtoul(magicChar, NULL, SETTINGS_BASE_10);

  if (storedMagic != ctx->configData.magic) {
    // No matching magic => no valid config found in FLASH. Use default values.
    DPRINTF("%lu != %lu. No config found in FLASH. Using default values.\n",
            storedMagic, ctx->configData.magic);
    return -1;
  }

  DPRINTF("Magic value found in FLASH: %lu. Loading existing values.\n",
          storedMagic);

  // Now read each entry in a loop, up to the area's slots, not the number of
  // defaults: another firmware may have stored keys this one has no default
  // for (Booster writes the global settings), in any order.
  uint16_t count = 0;
  while (count < maxEntries &&
         (currentAddress + sizeof(SettingsConfigEntry)) <=
             (uint8_t *)(ctx->flashSettingsOffset + XIP_BASE +
                         ctx->flashSettingsSize)) {
    SettingsConfigEntry entry = {0};
    memcpy(&entry, currentAddress, sizeof(SettingsConfigEntry));
    currentAddress += sizeof(SettingsConfigEntry);

    if (entry.key[0] == '\0') {
      // This indicates we've reached the end
      break;
    }
    if (checkKeyFormat(entry.key) != 0) {
      DPRINTF(
          "Invalid key format for key at address %p. "
          "Likely end of entries in FLASH.\n",
          (void *)currentAddress);
      break;
    }

    if (checkTypeFormat(entry.dataType) != 0) {
      DPRINTF(
          "Invalid type format for key %.*s stored. "
          "Likely end of entries in FLASH.\n",
          SETTINGS_MAX_KEY_LENGTH, entry.key);
      break;
    }

    // Overwrite the matching default entry in ctx->configData
    // if it exists:
    for (size_t i = 0; i < ctx->configData.count; i++) {
      if (strncmp(ctx->configData.entries[i].key, entry.key,
                  SETTINGS_MAX_KEY_LENGTH) == 0) {
        ctx->configData.entries[i] = entry;
        break;  // Found the match, updated, done
      }
    }
    count++;
  }

  return 0;
}

/*
 * -----------
 * PUBLIC API IMPLEMENTATION
 * -----------
 */

int settings_init(SettingsContext *ctx,
                  const SettingsConfigEntry *defaultEntries,
                  uint16_t defaultNumEntries, uint32_t flashOffset,
                  uint32_t flashSize, uint16_t magic, uint16_t version) {
  // 1) Validate/Assign flash parameters. These guard the erase and program
  // ranges, so they are checked at run time: every build type defines NDEBUG,
  // which removes assert().
  if (flashSize % SETTINGS_FLASH_PAGE_SIZE != 0) {
    DPRINTF("Error: flash size %lu is not a multiple of the %u-byte page.\n",
            (unsigned long)flashSize, (unsigned)SETTINGS_FLASH_PAGE_SIZE);
    return -1;
  }
  ctx->flashSettingsSize = flashSize;
  if (flashOffset % SETTINGS_FLASH_PAGE_SIZE != 0) {
    DPRINTF("Error: flash offset 0x%lx is not page-aligned.\n",
            (unsigned long)flashOffset);
    return -1;
  }
  ctx->flashSettingsOffset = flashOffset;

  DPRINTF("Flash settings size: %lu\n", (unsigned long)ctx->flashSettingsSize);
  DPRINTF("Flash settings offset: 0x%lx\n",
          (unsigned long)ctx->flashSettingsOffset);

  // 2) Allocate memory for all possible entries
  size_t maxEntries = ctx->flashSettingsSize / sizeof(SettingsConfigEntry);
  DPRINTF("Max entries count: %zu\n", maxEntries);

  if (defaultNumEntries > maxEntries) {
    DPRINTF("Error: %u default entries do not fit in %zu slots.\n",
            (unsigned)defaultNumEntries, maxEntries);
    return -1;
  }
  DPRINTF("Default entries count: %d\n", defaultNumEntries);

  // 3) Prepare the configData structure
  ctx->configData.entries =
      (SettingsConfigEntry *)malloc(ctx->flashSettingsSize);
  if (!ctx->configData.entries) {
    DPRINTF("Error: Unable to allocate memory for config entries.\n");
    return -1;
  }
  ctx->configData.count = 0;

  // 4) Build the 32-bit magic from (magic << 16) | version
  ctx->configData.magic =
      ((uint32_t)magic << SETTINGS_SHIFT_LEFT_16_BITS) | version;
  DPRINTF("Combined magic: 0x%08lx\n", (unsigned long)ctx->configData.magic);

  // 5) Create an augmented default array with the MAGICVERSION entry at the
  // front.
  defaultNumEntries++;  // Add one for the magic entry
  SettingsConfigEntry *defaultEntriesWithMagic = (SettingsConfigEntry *)malloc(
      defaultNumEntries * sizeof(SettingsConfigEntry));
  if (!defaultEntriesWithMagic) {
    DPRINTF(
        "Error: Unable to allocate memory for default entries with magic.\n");
    return -1;
  }

  // Fill the special "MAGICVERSION" entry
  char magicValue[SETTINGS_MAX_VALUE_LENGTH];
  snprintf(magicValue, sizeof(magicValue), "%lu",
           (unsigned long)ctx->configData.magic);
  SettingsConfigEntry magicEntry = {
      SETTINGS_MAGICVERSION_KEY, SETTINGS_TYPE_INT, {0}};
  strncpy(magicEntry.value, magicValue, SETTINGS_MAX_VALUE_LENGTH - 1);
  magicEntry.value[SETTINGS_MAX_VALUE_LENGTH - 1] = '\0';

  // Put the magic entry first, then copy the user’s defaults
  defaultEntriesWithMagic[0] = magicEntry;
  memcpy(defaultEntriesWithMagic + 1, defaultEntries,
         (defaultNumEntries - 1) * sizeof(SettingsConfigEntry));

  // 6) Load from flash (or default) into ctx->configData
  int error =
      settingsLoadAllEntries(ctx, defaultEntriesWithMagic,
                             (uint16_t)defaultNumEntries, (uint16_t)maxEntries);

  free(defaultEntriesWithMagic);

  // Return the number of entries loaded, or error
  return (error == 0 ? (int)ctx->configData.count : error);
}

int settings_deinit(SettingsContext *ctx) {
  if (!ctx) return -1;

  // Reset the entire structure
  if (ctx->configData.entries) {
    free(ctx->configData.entries);
    ctx->configData.entries = NULL;
  }
  ctx->configData.count = 0;
  ctx->flashSettingsSize = SETTINGS_DEFAULT_FLASH_SIZE;
  ctx->flashSettingsOffset = 0;

  return 0;
}

int __not_in_flash_func(settings_save)(SettingsContext *ctx,
                                       bool disable_interrupts) {
  if (!ctx) return -1;

  // Check if we don't exceed the reserved space
  size_t totalUsed = ctx->configData.count * sizeof(SettingsConfigEntry);
  if (totalUsed > ctx->flashSettingsSize) {
    DPRINTF("Error: config size %zu exceeds reserved space %u.\n", totalUsed,
            ctx->flashSettingsSize);
    return -1;
  }

  DPRINTF("Writing %zu entries to FLASH (size=%zu bytes).\n",
          ctx->configData.count, totalUsed);

  size_t programSize = 0;
  uint8_t *padded = NULL;

  if (totalUsed > 0) {
    // Pad to flash page size, but never exceed the reserved region.
    programSize = ((totalUsed + SETTINGS_FLASH_PAGE_SIZE - 1) /
                   SETTINGS_FLASH_PAGE_SIZE) *
                  SETTINGS_FLASH_PAGE_SIZE;
    if (programSize > ctx->flashSettingsSize) {
      programSize = ctx->flashSettingsSize;
    }

    padded = (uint8_t *)malloc(programSize);
    if (padded == NULL) {
      DPRINTF("Error: Unable to allocate padding buffer.\n");
      return -1;
    }
    memset(padded, 0xFF, programSize);  // match erased flash default
    memcpy(padded, ctx->configData.entries,
           totalUsed < programSize ? totalUsed : programSize);
  }

  uint32_t ints = 0;
  if (disable_interrupts) {
    ints = save_and_disable_interrupts();
    DPRINTF("Interrupts disabled for flash programming.\n");
  }
  flash_range_erase(ctx->flashSettingsOffset, ctx->flashSettingsSize);
  DPRINTF("Flash erased at offset 0x%lx, size %lu bytes.\n",
          (unsigned long)ctx->flashSettingsOffset,
          (unsigned long)ctx->flashSettingsSize);
  if (programSize > 0) {
    flash_range_program(ctx->flashSettingsOffset, padded, programSize);
    DPRINTF("Flash programmed at offset 0x%lx, size %zu bytes.\n",
            (unsigned long)ctx->flashSettingsOffset, programSize);
  }

  if (disable_interrupts) {
    restore_interrupts(ints);
    DPRINTF("Interrupts restored after flash programming.\n");
  }

  if (padded) {
    free(padded);
  }

  return 0;
}

int settings_erase(SettingsContext *ctx) {
  if (!ctx) return -1;

  // Erase the flash region
  uint32_t ints = save_and_disable_interrupts();
  flash_range_erase(ctx->flashSettingsOffset, ctx->flashSettingsSize);
  restore_interrupts(ints);

  // Free and reset
  if (ctx->configData.entries) {
    free(ctx->configData.entries);
    ctx->configData.entries = NULL;
  }
  ctx->configData.count = 0;

  return 0;
}

SettingsConfigEntry *settings_find_entry(SettingsContext *ctx,
                                         const char *key) {
  if (!ctx) return NULL;
  if (checkKeyFormat(key) != 0) {
    DPRINTF("Invalid key format for key %s.\n", key);
    return NULL;
  }

  for (size_t i = 0; i < ctx->configData.count; i++) {
    if (strncmp(ctx->configData.entries[i].key, key, SETTINGS_MAX_KEY_LENGTH) ==
        0) {
      return &ctx->configData.entries[i];
    }
  }
  DPRINTF("Key %s not found.\n", key);
  return NULL;
}

/**
 * @brief Internal helper to update an entry if it exists.
 */
static int settingsUpdateEntry(SettingsContext *ctx, const char *key,
                               SettingsDataType dataType, const char *value) {
  if (checkKeyFormat(key) != 0) {
    DPRINTF("Invalid key format: %s\n", key);
    return -1;
  }
  if (checkTypeFormat(dataType) != 0) {
    DPRINTF("Invalid data type for key: %s\n", key);
    return -1;
  }

  for (size_t i = 0; i < ctx->configData.count; i++) {
    if (strncmp(ctx->configData.entries[i].key, key, SETTINGS_MAX_KEY_LENGTH) ==
        0) {
      // Key found, update
      ctx->configData.entries[i].dataType = dataType;
      strncpy(ctx->configData.entries[i].value, value,
              SETTINGS_MAX_VALUE_LENGTH - 1);
      ctx->configData.entries[i].value[SETTINGS_MAX_VALUE_LENGTH - 1] = '\0';
      return 0;
    }
  }
  DPRINTF("Key %s not found (cannot update).\n", key);
  return -1;
}

int settings_put_bool(SettingsContext *ctx, const char *key, bool value) {
  return settingsUpdateEntry(ctx, key, SETTINGS_TYPE_BOOL,
                             value ? "true" : "false");
}

int settings_put_string(SettingsContext *ctx,
                        const char key[SETTINGS_MAX_KEY_LENGTH],
                        const char *value) {
  if (!value) {
    DPRINTF("Error: NULL value for string key %s\n", key);
    return -1;
  }
  char buffer[SETTINGS_MAX_VALUE_LENGTH];
  strncpy(buffer, value, SETTINGS_MAX_VALUE_LENGTH - 1);
  buffer[SETTINGS_MAX_VALUE_LENGTH - 1] = '\0';
  return settingsUpdateEntry(ctx, key, SETTINGS_TYPE_STRING, buffer);
}

int settings_put_integer(SettingsContext *ctx, const char *key, int value) {
  char buffer[SETTINGS_MAX_VALUE_LENGTH];
  snprintf(buffer, sizeof(buffer), "%d", value);
  buffer[SETTINGS_MAX_VALUE_LENGTH - 1] = '\0';
  return settingsUpdateEntry(ctx, key, SETTINGS_TYPE_INT, buffer);
}

/**
 * @brief Print the current configuration in a tabular format.
 */
void settings_print(SettingsContext *ctx, char *buffer) {
  if (!ctx) return;

  // We'll use a fixed-size buffer if none is provided
  size_t remaining = 2048;
  char *outputBuffer = NULL;

  if (buffer == NULL) {
    // Allocate a buffer if none is provided
    outputBuffer = (char *)malloc(remaining);
    if (!outputBuffer) {
      DPRINTF("Error: Unable to allocate memory for output buffer.\n");
      return;
    }
  } else {
    // Use the provided buffer
    outputBuffer = buffer;
  }

  char *ptr = outputBuffer;
  size_t len = 0;

  // Loop through each entry
  for (size_t i = 0; i < ctx->configData.count && remaining > 0; i++) {
    const char *typeStr = "UNK";
    switch (ctx->configData.entries[i].dataType) {
      case SETTINGS_TYPE_INT:
        typeStr = "INT";
        break;
      case SETTINGS_TYPE_STRING:
        typeStr = "STR";
        break;
      case SETTINGS_TYPE_BOOL:
        typeStr = "BOOL";
        break;
      default:
        typeStr = "UNK";
        break;
    }

    // Print in the format: "KEY (TYPE): Value\n", except for secrets: the
    // result goes to the debug console, whose logs get saved and shared, and
    // to the ST's screen, so a key whose name says it holds a password prints
    // only whether one is set.
    const char *value = ctx->configData.entries[i].value;
    if (strstr(ctx->configData.entries[i].key, "PASSWORD") != NULL) {
      value = (value[0] != '\0') ? "<set>" : "<none>";
    }
    len = snprintf(ptr, remaining, "%s (%s): %s\n",
                   ctx->configData.entries[i].key, typeStr, value);

    ptr += len;
    remaining = (len < remaining) ? (remaining - len) : 0;
  }

  // Ensure null-termination
  if (remaining > 0) {
    *ptr = '\0';
  }

  // If no external buffer was provided, print and free
  if (buffer == NULL) {
    DPRINTFRAW("%s", outputBuffer);
    free(outputBuffer);
  }
}
