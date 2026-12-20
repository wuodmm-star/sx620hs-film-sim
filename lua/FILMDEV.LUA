--[[
@title Film filter: choose for last photo
@param a Develop every filter (0=choose one)
@default a 0
@range a 0 1
]]
-- Re-develops the newest DNG (RAW) photo with a film filter (.FLM in A/CHDK/CURVES)
-- using CHDK's RAW develop + the 12-bit curves module. Run it from playback:
-- Play button (ALT) -> shutter. Left/right = filter, SET = go, MENU = cancel.
-- It switches to shooting mode for the develop "shot", then back to playback.
-- Writes only a new JPEG (and turns RAW/DNG saving on if it was off).

local CURVES = "A/CHDK/CURVES"

local function newest_dng()
  local best, best_t
  local dirs = os.listdir("A/DCIM", false)
  if not dirs then return nil end
  for _, d in ipairs(dirs) do
    local dp = "A/DCIM/" .. d
    local st = os.stat(dp)
    if st and st.is_dir then
      local files = os.listdir(dp, false) or {}
      for _, f in ipairs(files) do
        if string.upper(f):match("%.DNG$") then
          local fs = os.stat(dp .. "/" .. f)
          if fs and not fs.is_dir and (not best_t or fs.mtime > best_t
               or (fs.mtime == best_t and f > best:match("[^/]+$"))) then
            best, best_t = dp .. "/" .. f, fs.mtime
          end
        end
      end
    end
  end
  return best
end

local function filters()
  local t = {}
  for _, f in ipairs(os.listdir(CURVES, false) or {}) do
    if string.upper(f):match("%.FLM$") then t[#t + 1] = f end
  end
  table.sort(t)
  return t
end

local function to_record()
  if get_mode() then return true end           -- already in shooting mode
  set_record(true)
  for i = 1, 50 do
    sleep(100)
    if get_mode() then sleep(500) return true end
  end
  return false
end

local function develop(dng, flm)
  local old_state, old_file = get_curve_state(), get_curve_file()
  -- (needs the film-filter DISKBOOT.BIN v3: the stock CHDK core dropped the argument here)
  set_curve_file(CURVES .. "/" .. flm)
  set_curve_state(1)
  set_raw_develop(dng)
  shoot()
  if old_file and old_file ~= "" then set_curve_file(old_file) end
  set_curve_state(old_state)                    -- normal photos stay unfiltered
end

-- RAW (DNG) saving must be on, otherwise there is nothing to develop later
local raw_on = get_raw()
if not (raw_on == true or raw_on == 1) or get_config_value(36) ~= 1 then
  set_raw(1)
  set_config_value(36, 1)
  print("RAW (DNG) saving was off: now ON.")
  print("Photos taken from now on can get filters.")
end

local dng = newest_dng()
if not dng then
  print("No DNG photo yet.")
  print("Take a photo in P or AUTO mode first.")
  wait_click(5000)
  return
end
local list = filters()
if #list == 0 then
  print("No filters in " .. CURVES)
  wait_click(5000)
  return
end

local chosen = {}
if a == 1 then
  chosen = list
else
  local i = 1
  while true do
    cls()
    print("Photo: " .. dng:match("[^/]+$"))
    print("Filter: < " .. list[i]:gsub("%.FLM$", "") .. " >  (" .. i .. "/" .. #list .. ")")
    print("SET = develop   MENU = cancel")
    wait_click(0)
    if is_key("left") then i = (i - 2) % #list + 1
    elseif is_key("right") then i = i % #list + 1
    elseif is_key("set") then chosen = { list[i] } break
    elseif is_key("menu") then print("cancelled") return
    end
  end
end

local was_play = not get_mode()
if not to_record() then
  print("could not switch to shooting mode")
  return
end
for _, f in ipairs(chosen) do
  print("developing " .. f .. " ...")
  local t0 = get_tick_count()
  develop(dng, f)
  print(string.format("done %.1f s", (get_tick_count() - t0) / 1000))
end
if was_play then set_record(false) end
print("New picture(s) saved.")
