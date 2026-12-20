/**
 * spark.ipc.ts - 续火花 IPC Handler
 */
import { ipcMain } from 'electron';
import { IPC_CHANNELS } from '../../shared/ipc-channels';
import { pythonEngine } from '../python-engine';
import { getDefaultScheduler } from '../scheduler';
import { getSparkSchedulerTaskStatus } from '../task-scheduler';
import { promptRiskVerification } from '../risk-verification';
import { getSharedDataDir } from '../shared-data-dir';

export function registerSparkHandlers(): void {
  // 发送火花
  ipcMain.handle(IPC_CHANNELS.SPARK_SEND, async (_event, force?: boolean, users?: string[]) => {
    try {
      const selectedUsers = Array.isArray(users) ? users.filter((user) => typeof user === 'string' && user.trim()) : undefined;
      if (selectedUsers?.length === 0) return { success: false, sentCount: 0, failCount: 0, error: '请选择目标好友' };
      const dataDir = getSharedDataDir();
      let result = await pythonEngine.send(!!force, selectedUsers, dataDir);
      if (result.captchaRequired) {
        const verified = await promptRiskVerification(dataDir);
        if (verified && !result.sentCount) result = await pythonEngine.send(!!force, selectedUsers, dataDir);
      }

      return {
        success: result.success === true,
        sentCount: result.sentCount || 0,
        failCount: result.failCount || 0,
        failedUsers: result.failedUsers || [],
        screenshots: result.screenshots || [],
        message: result.message,
        error: result.error,
        captchaRequired: result.captchaRequired === true,
      };
    } catch (err) {
      return { success: false, sentCount: 0, failCount: 0, failedUsers: [], screenshots: [], error: String(err) };
    }
  });

  // 获取火花状态
  ipcMain.handle(IPC_CHANNELS.SPARK_STATUS, async () => {
    try {
      const [statusResult, scheduler] = await Promise.all([
        pythonEngine.status(),
        Promise.resolve(getDefaultScheduler()),
      ]);
      return {
        success: statusResult.success !== false,
        sentToday: statusResult.sentToday === true,
        streak: statusResult.streak || 0,
        days: statusResult.days || {},
        daysUpdatedAt: statusResult.daysUpdatedAt || null,
        friendCount: statusResult.friendCount || 0,
        cookieValid: statusResult.cookieValid === true,
        cookieTotal: statusResult.cookieTotal || 0,
        cookieValidCount: statusResult.cookieValidCount || 0,
        cookieNames: statusResult.cookieNames || [],
        avatars: statusResult.avatars || {},
        lastSend: statusResult.lastSend || null,
        sentUsers: statusResult.sentUsers || [],
        sendRecords: statusResult.sendRecords || [],
        schedulerRunning: scheduler.isRunning(),
      };
    } catch (err) {
      return {
        success: false,
        sentToday: false,
        streak: 0,
        days: {},
        cookieValid: false,
        lastSend: null,
        schedulerRunning: false,
        error: String(err),
      };
    }
  });

  // 刷新火花天数
  ipcMain.handle(IPC_CHANNELS.SPARK_REFRESH_DAYS, async (_event, force = false) => {
    try {
      const dataDir = getSharedDataDir();
      let result = await pythonEngine.refreshDays(!!force, dataDir);
      if (result.captchaRequired && await promptRiskVerification(dataDir)) {
        result = await pythonEngine.refreshDays(!!force, dataDir);
      }
      return { success: result.success === true, observedCount: result.observedCount, error: result.error };
    } catch (err) {
      return { success: false, error: String(err) };
    }
  });

  // 调度器状态
  ipcMain.handle(IPC_CHANNELS.SPARK_SCHEDULER_STATUS, async () => {
    const scheduler = getDefaultScheduler();
    const task = await getSparkSchedulerTaskStatus();
    return { success: true, ...scheduler.getStatus(), task };
  });
}
