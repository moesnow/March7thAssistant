package org.march7th.deviceservice.core;

import org.json.JSONArray;
import org.json.JSONObject;
import org.junit.Test;

import static org.junit.Assert.*;

public class StartupDiagnosticsTest {
    @Test
    public void globalSnapshotCacheCannotOverwriteTheLastGameWindow() throws Exception {
        JSONArray windows = StartupDiagnostics.gameWindows("WINDOW MANAGER WINDOWS (dumpsys window game.pkg)\n"
                + "  Window #0 Window{abc u0 game.pkg/.Main}:\n"
                + "    mDisplayId=111 taskId=397\n    mHasSurface=true\n\n"
                + "  mCurrentFocus=Window{def u0 other.pkg/.Main}\n"
                + "  TaskSnapshotCache\n    Entry taskId=316\n    mDisplayId=0 isVisible=false\n", "game.pkg");
        assertEquals(1, windows.length());
        JSONObject window = windows.getJSONObject(0);
        assertEquals("397", window.getString("taskId"));
        assertEquals("111", window.getString("mDisplayId"));
        assertFalse(window.has("isVisible"));
        assertEquals("true", window.getString("mHasSurface"));
    }

    @Test
    public void globalFieldsCannotSupplyAMissingWindowTaskId() throws Exception {
        JSONArray windows = StartupDiagnostics.gameWindows("  Window #0 Window{abc u0 game.pkg/.Main}:\n"
                + "    mDisplayId=111\n\n  TaskSnapshotCache\n    Entry taskId=316\n", "game.pkg");
        assertFalse(windows.getJSONObject(0).has("taskId"));
    }

    @Test
    public void focusMustBeExplicitAndBelongToTheTargetDisplay() {
        // Android 12 的 DisplayContent.dump 把 mCurrentFocus 固定缩进两个空格，和 Display 标题同级。
        String dump = "  Display: mDisplayId=0\n  mLayoutSeq=4\n  mCurrentFocus=Window{abc u0 game.pkg/.Main}\n"
                + "  Display: mDisplayId=111\n  mLayoutSeq=5\n  mCurrentFocus=null\n";
        assertEquals("game", StartupDiagnostics.windowFocus(dump, "game.pkg", 0));
        assertEquals("none", StartupDiagnostics.windowFocus(dump, "game.pkg", 111));
        assertEquals("unknown", StartupDiagnostics.windowFocus(dump, "game.pkg", 112));
        assertEquals("other", StartupDiagnostics.windowFocus(dump.replace("=null", "=Window{abc u0 other.pkg/.Main}"), "game.pkg", 111));
        assertEquals("unknown", StartupDiagnostics.windowFocus("Permission Denial", "game.pkg", 111));
        assertEquals("unknown", StartupDiagnostics.windowFocus("  Display: mDisplayId=111\n"
                + "WINDOW MANAGER GLOBAL\n    mCurrentFocus=null\n", "game.pkg", 111));
    }

    @Test
    public void windowVisibilityBelongsToTheReportedActivityAndDisplay() throws Exception {
        JSONArray windows = StartupDiagnostics.gameWindows("Window #0 Window{abc u0 game.pkg/.Main}:\n"
                + "    mDisplayId=103 taskId=355\n    mHasSurface=true\n    isVisible=false\n"
                + "Window #1 Window{def u0 other.pkg/.Login}:\n    isVisible=true\n"
                + "Window #2 Window{ghi u0 game.pkg/.SDK}:\n    mDisplayId=0\n", "game.pkg");
        assertEquals(2, windows.length());
        assertEquals("false", windows.getJSONObject(0).getString("isVisible"));
        assertEquals("103", windows.getJSONObject(0).getString("mDisplayId"));
        assertEquals("game.pkg/.SDK", windows.getJSONObject(1).getString("activity"));
    }

    @Test
    public void android17AppendedFrontendStateKeepsTheExistingOutputLayerFields() throws Exception {
        String layer = "- Output Layer 0x123(game.pkg/.Main)";
        String original = "  " + layer + "\n      buffer: slot=2\n";
        // Android 17 的 OutputLayer.dump 在原有字段后追加前端合成状态。
        String frontend = "      isSecure=false geomUsesSourceCrop=true\n"
                + "      composition type=DEVICE (2)\n      buffer: buffer=0x1234\n";
        for (boolean android17 : new boolean[]{false, true}) {
            JSONObject layers = StartupDiagnostics.gameLayers(original + (android17 ? frontend : "")
                    + "  - Output Layer 0x456(other.pkg/.Main)\n      buffer: buffer=0x9999\n", "game.pkg");
            assertEquals(1, layers.length());
            JSONArray fields = layers.getJSONArray(layer);
            assertEquals("slot=2", fields.getString(0));
            assertEquals(android17 ? 3 : 1, fields.length());
            if (android17) {
                assertEquals("composition type=DEVICE", fields.getString(1));
                assertEquals("buffer=0x1234", fields.getString(2));
            }
        }
    }

    @Test
    public void reportsAvailableBufferFieldsWithoutAssigningOtherLayersToTheGame() throws Exception {
        String old = "- Output Layer 0x123(game.pkg/.Main)";
        String blast = "Layer [100] SurfaceView[game.pkg/.Main](BLAST)#100";
        JSONObject layers = StartupDiagnostics.gameLayers("  " + old + "\n"
                + "      composition type=INVALID\n      buffer: slot=-1\n"
                + "  - Output Layer 0x456(another.pkg/.Main)\n      buffer: slot=2\n"
                + "    " + blast + "\n      visible reason= buffer=487 frame=12\n"
                + "    Some vendor section\n      slot=3\n", "game.pkg");
        assertEquals(2, layers.length());
        assertEquals("[\"composition type=INVALID\",\"slot=-1\"]", layers.getJSONArray(old).toString());
        assertEquals("[\"buffer=487\",\"frame=12\"]", layers.getJSONArray(blast).toString());
        assertEquals(0, StartupDiagnostics.gameLayers("Permission Denial", "game.pkg").length());
    }

    @Test
    public void parsesProcessStateAndCgroupFreezerFieldsSafely() throws Exception {
        assertEquals("D", StartupDiagnostics.parseProcStatState("21696 (com.miHoYo.hkrpg) D 1 2 3"));
        assertEquals("S", StartupDiagnostics.parseProcStatState("21696 (name (with) parens) S 1 2"));
        assertNull(StartupDiagnostics.parseProcStatState("malformed"));

        String cgroups = "2:cpu:/background\n1:freezer:/frozen\n0::/uid_10312/pid_21696\n";
        JSONArray parsed = StartupDiagnostics.parseCgroups(cgroups);
        assertEquals(3, parsed.length());
        assertEquals("0::/uid_10312/pid_21696", parsed.getString(2));
        assertEquals("/uid_10312/pid_21696", StartupDiagnostics.cgroupV2Path(cgroups));
        assertEquals("", StartupDiagnostics.cgroupV2Path("0::/\n"));
        assertNull(StartupDiagnostics.cgroupV2Path("0::/../etc/passwd\n"));
        assertNull(StartupDiagnostics.cgroupV2Path("0::/uid_10312/with space\n"));

        assertEquals(Integer.valueOf(1), StartupDiagnostics.parseCgroupFrozen("populated 1\nfrozen 1\n"));
        assertEquals(Integer.valueOf(0), StartupDiagnostics.parseCgroupFrozen("frozen 0\n"));
        assertNull(StartupDiagnostics.parseCgroupFrozen("populated 1\n"));
        assertEquals(Integer.valueOf(1), StartupDiagnostics.parseBinaryFlag("1\n"));
        assertEquals(Integer.valueOf(0), StartupDiagnostics.parseBinaryFlag("0"));
        assertNull(StartupDiagnostics.parseBinaryFlag("2"));
    }
}
