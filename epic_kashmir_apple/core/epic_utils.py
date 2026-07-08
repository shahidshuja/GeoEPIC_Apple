"""
epic_utils.py
-------------
Shared utility functions used by both the full grid runner
and the calibration runner. Kept here to avoid code duplication.

Functions:
  write_sit()          - Update EPIC.sit with polygon centroid coordinates
  calibrate_crop_dat() - Modify apple crop parameters in crop.dat
  parse_acy()          - Parse EPIC0810.ACY output file
  run_epic()           - Run EPIC0810.exe for one simulation folder
"""

import os
import subprocess

SEP = bytes([13, 10])   # CRLF - required by most EPIC0810 input files


def enable_auto_irrigation(run_dir, engine_dir, opc_filename,
                            bir=0.6, implement_id=530, irr_code=5,
                            vimx=None, armn=None, armx=None):
    """
    Enable EPIC's AUTO-IRRIGATION trigger, so the crop is irrigated only
    when it actually becomes water-stressed - not on a fixed calendar
    schedule, and not left purely rainfed either. This models the
    real-world "hybrid" behaviour described by field knowledge: irrigate
    opportunistically when water is short, otherwise rely on rainfall.

    WHY THIS IS NEEDED:
    Investigation confirmed KASH01.OPC has NO irrigation operation at all
    (every IHC code in its schedule was pesticide/fertilize/plant/harvest/
    kill - none were IHC=8 "irrigate"), and EPICCONT.DAT's BIR (irrigation
    trigger) field was 0.00, meaning auto-irrigation was completely
    disabled. The crop was 100% rainfed, which is why a heavily-reduced
    precip_factor caused multi-year water stress to compound with nothing
    to counteract it.

    A first attempt patched only EPICCONT.DAT (BIR) and the .ops file
    (IAUI) - both patches applied correctly, but EPIC0810.exe still
    reported IRGA=0 every year, no different from a pure rainfed run.
    The missing piece: EPIC.sit (the SITE file) carries its own
    independent IRR field (site-level irrigation TYPE/method code) on its
    physical Line 6. This was found to be 0 ("dryland") in this project's
    actual site file - meaning the site itself was explicitly flagged as
    non-irrigated, which appears to override/gate auto-irrigation
    regardless of BIR/IAUI. All three settings need to agree for
    auto-irrigation to actually occur.

    THREE FILES ARE PATCHED (byte offsets verified against actual files
    from this project, not just the abstract manual column numbers -
    always re-verify if your engine's files are laid out differently):

    1. EPICCONT.DAT (control file), confirmed record-4 layout: ten
       uniform 8-character fields -
         ANG0[0:8] STD0[8:16] UXP[16:24] DIAM[24:32] ACW[32:40]
         BIR[40:48] EFI[48:56] VIMX[56:64] ARMN[64:72] ARMX[72:80]
       BIR = irrigation trigger:
         0    = auto-irrigation off (manual/no schedule)
         0-1  = plant water-stress factor threshold (higher = irrigate
                sooner, at less stress; lower = tolerate more stress
                before irrigating - i.e. more "rainfed-leaning")
       VIMX/ARMN/ARMX (max annual volume, min/max single application,
       all mm) are left at the engine's existing values unless overridden
       - they already looked like sane generic bounds (2000/199.9/1000mm).

    2. filename.ops (here KASH01.OPC), confirmed line-2 layout: two
       4-character fields - LUN[0:4] IAUI[4:8]. IAUI is the ID number of
       an irrigation implement from TILL0810.dat that fires when BIR's
       threshold is crossed. Any ID with IHC=8 in TILL0810.dat works;
       default here is 530 (a drip-irrigation implement in this engine's
       till.dat) since drip is the common choice for water-limited
       orchard irrigation, matching "irrigate only if a water source is
       available" rather than assuming unlimited flood/furrow water.

    3. EPIC.sit (site file), confirmed physical-Line-6 layout: eight
       uniform 4-character fields -
         IRR[0:4] IRI[4:8] IFA[8:12] IFD[12:16] IDR0[16:20] IDF0[20:24]
         MNU[24:28] IMW[28:32]
       IRR = site-level irrigation type/method code:
         0 = dryland (this project's actual site file had this - the
             real reason auto-irrigation never fired even with BIR/IAUI
             set correctly)
         1 = sprinkler, 2 = furrow, 3 = fertigation, 4 = lagoon, 5 = drip
       Default irr_code=5 (drip) to match implement_id=530.

    IMPORTANT CAVEAT: bir=0.6, implement_id=530, and irr_code=5 are
    reasonable STARTING ASSUMPTIONS, not validated calibration values.
    The correct threshold/method for a real orchard's actual water access
    depends on local knowledge (how often/how much water is actually
    available) that should come from whoever has that field knowledge -
    treat this as a testable default, not a scientifically validated
    setting.

    Returns (ok: bool, message: str or None).
    """
    # ---- Patch EPICCONT.DAT: set BIR (and optionally VIMX/ARMN/ARMX) ----
    cont_path = os.path.join(run_dir, "EPICCONT.DAT")
    if not os.path.exists(cont_path):
        return False, "EPICCONT.DAT not found in run_dir (write_epiccont must run first)"

    with open(cont_path, "rb") as f:
        raw = f.read()
    lines = raw.split(b"\n")
    if len(lines) < 4:
        return False, "EPICCONT.DAT has fewer than 4 lines - unexpected layout"

    line4 = lines[3].decode("utf-8", errors="replace").rstrip("\r")
    if len(line4) < 80:
        return False, (
            f"EPICCONT.DAT line 4 is shorter than expected ({len(line4)} "
            f"chars) - layout may differ. BIR NOT updated."
        )

    FIELD_W = 8
    fields = [line4[i:i + FIELD_W] for i in range(0, 80, FIELD_W)]
    try:
        old_bir  = float(fields[5])
        old_vimx = float(fields[7])
        old_armn = float(fields[8])
        old_armx = float(fields[9])
    except ValueError:
        return False, (
            f"Could not parse BIR/VIMX/ARMN/ARMX at expected offsets "
            f"(got {fields[5:10]!r}) - layout differs from confirmed "
            f"format. BIR NOT updated."
        )

    fields[5] = f"{bir:>8.2f}"
    if vimx is not None:
        fields[7] = f"{vimx:>8.1f}"
    if armn is not None:
        fields[8] = f"{armn:>8.1f}"
    if armx is not None:
        fields[9] = f"{armx:>8.1f}"

    lines[3] = "".join(fields).encode("utf-8")
    with open(cont_path, "wb") as f:
        f.write(b"\n".join(lines))

    # ---- Patch filename.ops: set IAUI (auto-irrigation implement ID) ----
    opc_path = os.path.join(run_dir, opc_filename)
    if not os.path.exists(opc_path):
        return False, f"{opc_filename} not found in run_dir"

    with open(opc_path, "rb") as f:
        raw_opc = f.read()
    opc_lines = raw_opc.split(b"\r\n") if b"\r\n" in raw_opc else raw_opc.split(b"\n")
    if len(opc_lines) < 2:
        return False, f"{opc_filename} has fewer than 2 lines - unexpected layout"

    line2 = opc_lines[1].decode("utf-8", errors="replace")
    lun_field = line2[0:4] if len(line2) >= 4 else line2.ljust(4)
    try:
        int(lun_field)
    except ValueError:
        return False, (
            f"Could not parse LUN at expected offset in {opc_filename} "
            f"line 2 (got {lun_field!r}). IAUI NOT set."
        )

    new_line2 = f"{lun_field}{implement_id:>4d}"
    opc_lines[1] = new_line2.encode("utf-8")
    newline = b"\r\n" if b"\r\n" in raw_opc else b"\n"
    with open(opc_path, "wb") as f:
        f.write(newline.join(opc_lines))

    # ---- Patch EPIC.sit: set IRR (site-level irrigation type code) ----
    # This is the piece that's easy to miss: BIR and IAUI alone were NOT
    # enough to make EPIC0810.exe actually apply irrigation water in
    # testing - IRGA stayed 0 every year even with both patched correctly.
    # EPIC.sit's own IRR field (confirmed at physical Line 6, columns
    # [0:4]) independently flags the site as dryland (0) vs irrigated
    # (1-5 by method) - a site flagged dryland appears to gate/override
    # the auto-irrigation trigger regardless of BIR/IAUI.
    sit_path = os.path.join(run_dir, "EPIC.sit")
    if not os.path.exists(sit_path):
        return False, "EPIC.sit not found in run_dir (write_sit must run first)"

    with open(sit_path, "rb") as f:
        raw_sit = f.read()
    sit_newline = b"\r\n" if b"\r\n" in raw_sit else b"\n"
    sit_lines = raw_sit.split(sit_newline)
    if len(sit_lines) < 6:
        return False, "EPIC.sit has fewer than 6 lines - unexpected layout"

    line6 = sit_lines[5].decode("utf-8", errors="replace")
    if len(line6) < 4:
        return False, (
            f"EPIC.sit line 6 is shorter than expected ({len(line6)} chars) "
            f"- layout may differ. IRR NOT updated."
        )
    old_irr_str = line6[0:4]
    try:
        old_irr = int(old_irr_str)
    except ValueError:
        return False, (
            f"Could not parse IRR at expected offset in EPIC.sit line 6 "
            f"(got {old_irr_str!r}). Layout differs from confirmed format - "
            f"IRR NOT updated."
        )
    if not (0 <= old_irr <= 15):
        return False, (
            f"IRR at expected offset looks implausible (got {old_irr}) - "
            f"refusing to overwrite. Check EPIC.sit layout."
        )

    new_line6 = f"{irr_code:>4d}" + line6[4:]
    sit_lines[5] = new_line6.encode("utf-8")
    with open(sit_path, "wb") as f:
        f.write(sit_newline.join(sit_lines))

    return True, (
        f"Auto-irrigation enabled: BIR {old_bir:.2f}->{bir:.2f} "
        f"(EPICCONT.DAT), IAUI={implement_id} (KASH01.OPC), "
        f"IRR {old_irr}->{irr_code} (EPIC.sit) "
        f"(VIMX={old_vimx if vimx is None else vimx}mm/yr, "
        f"ARMN={old_armn if armn is None else armn}mm, "
        f"ARMX={old_armx if armx is None else armx}mm)"
    )


def write_epiccont(run_dir, engine_dir, nbyr, iyr):
    """
    Update EPICCONT.DAT (EPIC0810 master control file) so the model actually
    simulates the years the user asked for, instead of the engine folder's
    hardcoded default.

    WHY THIS EXISTS:
    Relabeling/cycling weather data in the DLY file (see
    weather_fetcher.write_dly_from_cache) is NOT enough on its own.
    EPIC0810.exe reads the number of years to run (NBYR) and the starting
    year (IYR) from EPICCONT.DAT's first record, independent of the DLY
    file contents. Until this record is patched per-run, the DLY years and
    the model's internal year counter disagree, and the ACY output years
    are silently wrong.

    CONFIRMED FILE FORMAT (from an actual EPICCONT.DAT sample, verified via
    run_epic_test.py's before/after diagnostic):
      Record 1 is a run of UNIFORM 4-character-wide Fortran integer fields:
        columns [0:4]  = NBYR  (I4, e.g. "  40")
        columns [4:8]  = IYR   (I4, e.g. "1960")
        columns [8:12], [12:16], ... = 18 further I4 fields (unrelated,
          left untouched)
      Total record-1 width observed: 80 characters (20 fields x 4 chars).
      (An earlier chat-pasted sample of this same line had its leading
      spaces trimmed by the chat UI, which made NBYR/IYR look like a 2+4
      split with no space between them - always verify against the raw
      file, not a pasted/trimmed copy, when in doubt.)

    SAFETY CHECK: before overwriting, the current NBYR/IYR substrings at
    these offsets are read back and required to parse as plausible
    integers (NBYR 1-99, IYR 1900-2100). If your engine's EPICCONT.DAT
    uses a different layout, this check fails loudly instead of silently
    corrupting the file - update NBYR_COL_SLICE / IYR_COL_SLICE below to
    match your actual layout in that case.
    """
    NBYR_COL_SLICE = slice(0, 4)   # 4-char field
    IYR_COL_SLICE  = slice(4, 8)   # 4-char field, immediately after NBYR

    orig_path = os.path.join(engine_dir, "EPICCONT.DAT")
    if not os.path.exists(orig_path):
        return False, "EPICCONT.DAT not found in engine folder"

    with open(orig_path, "rb") as f:
        raw = f.read()
    lines = raw.split(b"\n")
    if not lines:
        return False, "EPICCONT.DAT is empty"

    line0 = lines[0].decode("utf-8", errors="replace").rstrip("\r")
    if len(line0) < IYR_COL_SLICE.stop:
        return False, (
            f"EPICCONT.DAT line 1 is shorter than expected "
            f"({len(line0)} chars) - layout may differ from the confirmed "
            f"format. NBYR/IYR NOT updated."
        )

    old_nbyr_str = line0[NBYR_COL_SLICE]
    old_iyr_str  = line0[IYR_COL_SLICE]
    try:
        old_nbyr = int(old_nbyr_str)
        old_iyr  = int(old_iyr_str)
    except ValueError:
        return False, (
            f"Could not parse NBYR/IYR at the expected byte offsets "
            f"(got {old_nbyr_str!r}/{old_iyr_str!r}). Your EPICCONT.DAT "
            f"layout differs from the confirmed format - NBYR/IYR NOT "
            f"updated. Check core/epic_utils.py write_epiccont()."
        )
    if not (1 <= old_nbyr <= 99) or not (1900 <= old_iyr <= 2100):
        return False, (
            f"NBYR/IYR at expected offsets look implausible "
            f"(NBYR={old_nbyr}, IYR={old_iyr}) - refusing to overwrite. "
            f"Check core/epic_utils.py write_epiccont() column offsets."
        )

    if nbyr > 9999:
        return False, f"nbyr={nbyr} exceeds the 4-character NBYR field width (max 9999)."
    if not (1900 <= iyr <= 9999):
        return False, f"iyr={iyr} does not fit the 4-character IYR field."

    new_line = (
        f"{nbyr:>4d}{iyr:>4d}" + line0[IYR_COL_SLICE.stop:]
    )
    lines[0] = new_line.encode("utf-8")

    with open(os.path.join(run_dir, "EPICCONT.DAT"), "wb") as f:
        f.write(b"\n".join(lines))

    return True, None


def write_sit(run_dir, lat, lon, engine_dir):
    """
    Update EPIC.sit with polygon point coordinates.
    Keeps original 3 header lines, only changes line 4 (coordinates).
    Maintains CRLF line endings required by EPIC.

    CRITICAL: line 4 must be index 3 (0-based) after splitting on CRLF.
    With only 2 header lines, EPIC reads the coordinate line as text -> crash.
    """
    orig_sit = os.path.join(engine_dir, "EPIC.sit")
    with open(orig_sit, "rb") as f:
        raw = f.read()
    lines = raw.split(SEP)

    lines[3] = (
        f"   {lat:.2f}   {lon:.2f}  1650.0"
        f"    0.00    0.00    0.00    0.00    0.00    0.00    0.00    0.00"
    ).encode()

    with open(os.path.join(run_dir, "EPIC.sit"), "wb") as f:
        f.write(SEP.join(lines))


def read_sol_layer_depths(engine_dir, sol_filename="EPIC.sol"):
    """
    Read the Z (depth-to-bottom-of-layer, m) row from the engine's
    template .SOL file - needed to map ISRIC's 6 fixed depth intervals
    onto however many layers this specific engine's template actually
    uses (3, in this project's case, at 0.23/0.80/1.50 m).
    Returns a list of floats, e.g. [0.23, 0.80, 1.50], or None on failure.
    """
    path = os.path.join(engine_dir, sol_filename)
    if not os.path.exists(path):
        return None
    with open(path, "rb") as f:
        raw = f.read()
    lines = raw.split(SEP)
    if len(lines) <= 3:
        return None
    z_row = lines[3].decode("utf-8", errors="replace")
    try:
        return [float(z_row[i:i + 8]) for i in range(0, len(z_row), 8)]
    except ValueError:
        return None


def write_sol(run_dir, engine_dir, soil_profile=None, sol_filename="EPIC.sol"):
    """
    Write a per-point EPIC0810 .SOL file, overriding only the soil
    properties we actually have real per-point data for (from
    soil_fetcher.py's ISRIC fetch or user raster sampling), while keeping
    every other property at the engine's original template values rather
    than fabricating data we don't have.

    CONFIRMED FILE FORMAT (verified against this project's actual
    EPIC.sol - uniform 8-character fields throughout, matching the manual
    cleanly, unlike EPICCONT.DAT/KASH01.OPC/EPIC.sit which all needed
    correction after checking real bytes):

      Line 1: title (untouched)
      Line 2 (10 x 8-char fields): SALB HSG FFC WTMN WTMX WTBL GWST GWMX
                                    RFT0 RFPK
      Line 3 (up to 10 x 8-char): TSLA XIDP RTN0 XIDK ZQT ZF ZTK FBM FHP XCC
      Line 4 onward: ONE PROPERTY PER ROW, ONE LAYER PER COLUMN (transposed
      from what you might expect - layers are columns, not rows):
        row 1  Z     (depth to bottom of layer, m)
        row 2  BD    (bulk density, T/m3)
        row 3  U     (wilting point, m/m)
        row 4  FC    (field capacity, m/m)
        row 5  SAN   (sand %)
        row 6  SIL   (silt %)
        row 7  WN    (initial organic N, g/T)
        row 8  PH
        row 9  SMB   (sum of bases, cmol/kg)
        row 10 WOC   (organic carbon %)
        row 11 CAC   (CaCO3 %)
        row 12 CEC   (cmol/kg)
        row 13 ROK   (coarse fragments %)
        row 14 CNDS  (initial NO3, g/T)
        row 15 PKRZ  (initial labile P, g/T)
        row 16 RSD   (initial residue, T/ha)
        row 17 BDD   (oven-dry bulk density, T/m3)
        row 18 PSP   (P sorption ratio)
        row 19 SATC  (saturated conductivity, mm/h)
        row 20 HCL   (lateral hydraulic conductivity, mm/h)
        row 21 WPO   (initial organic P, g/T)
        row 22 EXCK  (exchangeable K, g/T)
        row 23 ECND  (electrical conductivity, mmho/cm)
        row 24 STFR  (fraction interacting with NO3 leaching)
        row 25 ST    (initial water storage, fraction of FC)
        row 26 CPRV  (fraction to vertical crack/pipe flow)
        row 27 CPRH  (fraction to horizontal crack/pipe flow)
        row 28 WLS   (structural litter, kg/ha)

    HYBRID OVERRIDE: soil_profile (a dict of {SOL_var: value_or_list})
    only replaces rows it has data for. All other rows are copied
    unchanged from the engine's original template. If SAN/SIL/CLAY are
    being overridden, U and FC are automatically re-estimated via a
    pedotransfer approximation (see soil_fetcher.estimate_u_fc) so a new
    texture doesn't silently keep the old texture's water-retention
    values - unless soil_profile explicitly also provides U/FC itself.

    soil_profile values can be a single number (applied to every layer,
    e.g. from single-depth user rasters) or a list matching the template's
    layer count (e.g. from ISRIC's depth-specific values).

    If soil_profile is None, this just copies the template unchanged
    (equivalent to the old behaviour) - lets callers use this
    unconditionally without a separate "did we have soil data" branch.
    """
    orig_path = os.path.join(engine_dir, sol_filename)
    with open(orig_path, "rb") as f:
        raw = f.read()
    lines = raw.split(SEP)

    out_path = os.path.join(run_dir, sol_filename)
    if not soil_profile:
        with open(out_path, "wb") as f:
            f.write(raw)
        return True, None

    # Row 4 (index 3) onward = property rows, in the fixed order above.
    PROPERTY_ROW_ORDER = [
        "Z", "BD", "U", "FC", "SAN", "SIL", "WN", "PH", "SMB", "WOC",
        "CAC", "CEC", "ROK", "CNDS", "PKRZ", "RSD", "BDD", "PSP", "SATC",
        "HCL", "WPO", "EXCK", "ECND", "STFR", "ST", "CPRV", "CPRH", "WLS",
    ]
    FIRST_PROP_LINE = 3  # 0-indexed; line 4 in 1-based file terms

    # Determine layer count and width from the template's first data row.
    if len(lines) <= FIRST_PROP_LINE:
        return False, "EPIC.sol has fewer lines than expected - unexpected layout"
    first_row = lines[FIRST_PROP_LINE].decode("utf-8", errors="replace")
    n_layers = len(first_row) // 8
    if n_layers < 1:
        return False, "Could not determine layer count from EPIC.sol - unexpected layout"

    def to_layer_list(value):
        if isinstance(value, (list, tuple)):
            vals = list(value)
            if len(vals) < n_layers:
                vals = vals + [vals[-1]] * (n_layers - len(vals))
            return vals[:n_layers]
        return [value] * n_layers

    profile = dict(soil_profile)

    # Auto pedotransfer for U/FC if texture changed and caller didn't
    # already supply U/FC directly.
    if ("SAN" in profile or "SIL" in profile or "CLAY" in profile) and (
        "U" not in profile or "FC" not in profile
    ):
        try:
            from .soil_fetcher import SoilFetcher
            san_list = to_layer_list(profile.get("SAN", 40))
            clay_list = to_layer_list(
                profile.get("CLAY", [100 - s - to_layer_list(profile.get("SIL", 30))[i]
                                      for i, s in enumerate(san_list)])
            )
            u_list, fc_list = [], []
            for s, c in zip(san_list, clay_list):
                u, fc = SoilFetcher.estimate_u_fc(s, c)
                u_list.append(u)
                fc_list.append(fc)
            profile.setdefault("U", u_list)
            profile.setdefault("FC", fc_list)
        except Exception:
            pass  # if pedotransfer fails, just leave template's U/FC as-is

    # Last line of defense: NEVER write a physically impossible value for
    # these properties, regardless of which upstream source it came from
    # (ISRIC, a user raster, a future data source). A bulk density or pH
    # of 0 was confirmed to hang/crash EPIC0810.exe rather than fail
    # cleanly - reject it here even if some earlier plausibility check
    # elsewhere didn't catch it, and fall back to the template's original
    # value for that specific row instead.
    MIN_PLAUSIBLE = {
        "BD": 0.3, "PH": 2.0, "U": 0.001, "FC": 0.01,
        "SAN": 0.0, "SIL": 0.0, "CEC": 0.1,
    }

    new_lines = list(lines)
    for var_name, value in profile.items():
        if var_name not in PROPERTY_ROW_ORDER:
            continue
        row_idx = FIRST_PROP_LINE + PROPERTY_ROW_ORDER.index(var_name)
        if row_idx >= len(lines):
            continue
        vals = to_layer_list(value)

        floor = MIN_PLAUSIBLE.get(var_name)
        if floor is not None and any(float(v) < floor for v in vals):
            # Skip this row entirely - keep the template's original value
            # rather than write something that could hang the model.
            continue

        new_lines[row_idx] = "".join(
            f"{float(v):>8.2f}" for v in vals
        ).encode("utf-8")

    with open(out_path, "wb") as f:
        f.write(SEP.join(new_lines))

    return True, None


def calibrate_crop_dat(run_dir, params):
    """
    Modify apple (crop 82) calibration parameters in crop.dat.

    CRITICAL: file byte count per line must not change.
    EPIC reads crop.dat by fixed character offsets.
    Any length change shifts all subsequent crops -> NBCX=0 crash (E010).

    Strategy: replace each value in-place using same character width.
    Values are right-justified to fit exactly within the original field width.

    Fields modified (crop 82 line):
      index 2  = WA    radiation use efficiency
      index 3  = HI    harvest index
      index 4  = TOP   optimal temperature
      index 5  = TBS   base temperature
      index 6  = DMLA  max leaf area index
      index 40 = IDC   always 4. (perennial workaround, never change)
    """
    crop_path = os.path.join(run_dir, "crop.dat")
    if not os.path.exists(crop_path):
        return

    with open(crop_path, "rb") as f:
        raw = f.read()

    orig_size = len(raw)
    lines = raw.split(b"\n")

    for i, line in enumerate(lines):
        parts = line.split()
        if not parts or parts[0] != b"82":
            continue

        changes = {
            2:  f"{params.get('cal_wa',   45.0):.1f}",
            3:  f"{params.get('cal_hi',    0.40):.2f}",
            4:  f"{params.get('cal_top',  22.0):.1f}",
            5:  f"{params.get('cal_tbs',   6.0):.1f}",
            6:  f"{params.get('cal_dmla',  3.0):.1f}",
            40: "4.",
        }

        l = line.decode("utf-8", errors="replace")
        pos = 0
        positions = []
        for _ in range(len(parts)):
            while pos < len(l) and l[pos] == " ":
                pos += 1
            s = pos
            while pos < len(l) and l[pos] != " ":
                pos += 1
            positions.append((s, pos))

        new_l = list(l)
        for idx, new_val in sorted(changes.items(), reverse=True):
            if idx >= len(positions):
                continue
            s, e = positions[idx]
            width = e - s
            new_l[s:e] = list(new_val.rjust(width)[:width])

        lines[i] = "".join(new_l).encode("utf-8")
        break

    new_raw = b"\n".join(lines)
    if len(new_raw) == orig_size:
        with open(crop_path, "wb") as f:
            f.write(new_raw)


def parse_acy(acy_path, expected_iyr=None):
    """
    Parse EPIC0810.ACY output file.
    Returns statistics dict or None if no data found.

    If expected_iyr is given, the parsed year column is checked against it.
    A mismatch means EPICCONT.DAT's NBYR/IYR patch (write_epiccont) did not
    take effect for this run - the caller should surface this as a loud
    warning rather than silently trusting the (wrong) year labels.

    ACY column mapping (0-based after split) - CONFIRMED against an actual
    ACY header line from this project's engine build:

      YR  RT# CPNM YLDG YLDF WCYD  HI  BIOM  RW YLN YLP YLC FTN FTP IRGA
       0   1   2    3    4    5    6   7     8   9  10  11  12  13   14

      IRDL WUEF GSET CAW  CRF  CQV COST COOP RYLG RYLF PSTF WS NS PS KS TS AS ...
       15   16   17  18   19   20   21   22   23   24   25  26 27 28 29 30 31

    An EARLIER version of this function had every index past YLDG (3) off
    by 2-4 columns - e.g. it read index 6 (HI, harvest index, a 0-1 ratio)
    and called it "biomass", when real BIOM is at index 7. It also read
    index 17 and called it "runoff" when that's actually CRF = growing
    season RAINFALL (mm); the real runoff is CQV at index 20 and was never
    parsed at all. And index 20 (COST = cost of production, $/ha) was
    being reported as "soil erosion, t/ha" - a different quantity in a
    different unit. EPIC0810's ACY file does not contain a soil-erosion
    column at all (that lives in the .ANN output file, which this engine
    isn't currently configured to produce) - so "erosion_mean" has been
    DROPPED rather than continuing to report a wrong number under that
    name. If real soil-erosion output is needed, EPICCONT.DAT's print
    control flags need to enable .ANN output and a separate parser is
    needed for it - flag this if you need it added.

    This was discovered by dumping raw ACY lines during hybrid-irrigation
    testing (via run_epic_test.py --verbose) and comparing them against
    the file's own header row - always trust an empirically-confirmed
    header over a remembered/assumed column order.
    """
    records = []
    with open(acy_path, "r", errors="replace") as f:
        for line in f:
            parts = line.split()
            if len(parts) < 37:
                continue
            try:
                year = int(parts[0])
                int(parts[1])   # rotation - must be integer
                records.append({
                    "year":   year,
                    "yield":  float(parts[3]),    # YLDG t/ha
                    "hi":     float(parts[6]),    # HI (harvest index, 0-1)
                    "biom":   float(parts[7]),    # BIOM t/ha
                    "yln":    float(parts[9]),    # YLN kg/ha
                    "ylp":    float(parts[10]),   # YLP kg/ha
                    "irga":   float(parts[14]),   # IRGA irrigation applied mm
                    "wuef":   float(parts[16]),   # WUEF kg/mm
                    "caw":    float(parts[18]),   # CAW crop available water mm
                    "rain":   float(parts[19]),   # CRF growing season rainfall mm
                    "runoff": float(parts[20]),   # CQV growing season runoff mm
                    "cost":   float(parts[21]),   # COST production cost $/ha
                    "ws":     float(parts[26]),   # WS water stress
                    "ns":     float(parts[27]),   # NS nitrogen stress
                    "ps":     float(parts[28]),   # PS phosphorus stress
                    "ts":     float(parts[30]),   # TS temperature stress
                    "as_":    float(parts[31]),   # AS aeration stress
                    "harv":   parts[36] if len(parts) > 36 else "",  # IHVD
                })
            except (ValueError, IndexError):
                continue

    if not records:
        return None

    import statistics

    def avg(key):
        return round(statistics.mean(r[key] for r in records), 3)

    yields = [r["yield"] for r in records]
    mean   = statistics.mean(yields)
    std    = statistics.stdev(yields) if len(yields) > 1 else 0.0

    years_seen    = sorted(set(r["year"] for r in records))
    year_mismatch = (
        expected_iyr is not None and years_seen and years_seen[0] != expected_iyr
    )

    return {
        "years_seen":    years_seen,
        "year_mismatch": year_mismatch,
        "mean":         round(mean, 3),
        "std":          round(std, 3),
        "min":          round(min(yields), 3),
        "max":          round(max(yields), 3),
        "n_years":      len(yields),
        "cv_pct":       round(std / mean * 100, 1) if mean > 0 else 0,
        "hi_mean":      avg("hi"),
        "biom_mean":    avg("biom"),
        "yln_mean":     avg("yln"),
        "ylp_mean":     avg("ylp"),
        "irga_mean":    avg("irga"),
        "wuef_mean":    avg("wuef"),
        "caw_mean":     avg("caw"),
        "rain_mean":    avg("rain"),
        "runoff_mean":  avg("runoff"),
        "cost_mean":    avg("cost"),
        "ws_mean":      avg("ws"),
        "ns_mean":      avg("ns"),
        "ps_mean":      avg("ps"),
        "ts_mean":      avg("ts"),
        "as_mean":      avg("as_"),
        "records":      records,
    }


def run_epic(args):
    """
    Worker function - runs EPIC0810.exe for one simulation folder.
    Designed to be called from ThreadPoolExecutor.
    Returns (pt_id, stats_dict_or_None, error_string_or_None)
    """
    if len(args) == 5:
        pt_id, run_dir, exe_path, timeout, expected_iyr = args
    else:
        pt_id, run_dir, exe_path, timeout = args
        expected_iyr = None
    acy_path = os.path.join(run_dir, "EPIC0810.ACY")

    try:
        subprocess.run(
            [exe_path],
            cwd=run_dir,
            capture_output=True,
            timeout=timeout
        )
    except subprocess.TimeoutExpired:
        return pt_id, None, f"Timeout after {timeout}s"
    except Exception as e:
        return pt_id, None, str(e)

    if not os.path.exists(acy_path) or os.path.getsize(acy_path) < 200:
        return pt_id, None, "ACY file empty or missing"

    stats = parse_acy(acy_path, expected_iyr=expected_iyr)
    if stats is None:
        return pt_id, None, "ACY parsed but no data rows found"

    return pt_id, stats, None
