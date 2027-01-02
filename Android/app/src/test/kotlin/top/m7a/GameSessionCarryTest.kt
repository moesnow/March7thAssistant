package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class GameSessionCarryTest {
    private val cn = MobileAccount("a", "A", "138******11", client = GameClient.CN)
    private val cnNext = MobileAccount("b", "B", "138******22", client = GameClient.CN)
    private val bilibili = MobileAccount("c", "C", "138******33", client = GameClient.BILIBILI)
    private val cloud = MobileAccount("d", "D", "138******44", client = GameClient.CLOUD)
    private val global = MobileAccount("e", "E", "138******55", client = GameClient.GLOBAL)
    private val inGame = { _: GameClient -> SwitchMode.IN_GAME }
    private val restart = { _: GameClient -> SwitchMode.RESTART }

    @Test
    fun consecutiveCnInGameAccountsKeepTheGameRunningBetweenThem() {
        assertTrue(keepsGameSession(cn, cnNext, inGame))
        assertTrue(keepsGameAlive(cn, inGame))
    }

    @Test
    fun restartModeStillClosesTheSessionBetweenAccounts() {
        assertFalse(keepsGameSession(cn, cnNext, restart))
        assertFalse(keepsGameAlive(cn, restart))
    }

    @Test
    fun lastAccountAndOtherClientsDoNotKeepTheSession() {
        assertFalse(keepsGameSession(cn, null, inGame))
        assertFalse(keepsGameSession(null, cn, inGame))
        assertFalse(keepsGameSession(cn, bilibili, inGame))
        assertFalse(keepsGameSession(cn, cloud, inGame))
        assertFalse(keepsGameSession(cn, global, inGame))
        assertFalse(keepsGameAlive(bilibili, inGame))
        assertFalse(keepsGameAlive(cloud, inGame))
        assertFalse(keepsGameAlive(global, inGame))
        assertFalse(keepsGameAlive(null, inGame))
    }

    @Test
    fun normalRotationEndDoesNothingWhenNoResidualClient() {
        assertEquals(null, initialClientRestoreCommand(null))
        assertEquals(null, initialClientRestoreCommand(null, residualSession = true))
    }

    @Test
    fun crashRestoreOnlyStopsLastClientWithoutLaunchingAnyGame() {
        val command = initialClientRestoreCommand(GameClient.CLOUD)!!
        assertEquals("am force-stop 'com.miHoYo.cloudgames.hkrpg'; ", command)
        assertFalse(command.contains("am start"))
        assertFalse(command.contains("monkey"))
    }

    @Test
    fun residualRestoreStopsLastClientAndLetsDeviceServiceSettle() {
        val command = initialClientRestoreCommand(GameClient.BILIBILI, residualSession = true)!!
        assertEquals("am force-stop 'com.miHoYo.hkrpg.bilibili'; sleep 1; ", command)
        assertFalse(command.contains("am start"))
        assertFalse(command.contains("monkey"))
    }
}
