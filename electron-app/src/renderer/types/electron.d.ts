export interface SparkStatusResult {
  success: boolean;
  sentToday: boolean;
  streak: number;
  days: Record<string, number>;
  daysUpdatedAt?: string | null;
  friendCount?: number;
  cookieValid: boolean;
  cookieTotal?: number;
  cookieValidCount?: number;
  cookieNames?: string[];
  error?: string;
  avatars?: Record<string, string>;
  lastSend: string | null;
  sentUsers?: string[];
  sendRecords?: SendRecord[];
  schedulerRunning: boolean | null;
}

export interface SendRecord {
  timestamp: string;
  date: string;
  users: string[];
  force: boolean;
  success: boolean;
}

export interface SparkSendResult {
  success: boolean;
  sentCount: number;
  failCount: number;
  failedUsers: string[];
  screenshots: string[];
  captchaRequired?: boolean;
  message?: string;
  error?: string;
}

export interface LoginQrcodeResult {
  success: boolean;
  cookieCount?: number;
  loginMethod?: string;
  elapsed?: number;
  browserPid?: number | null;
  error?: string;
}

export interface LoginPollResult {
  success: boolean;
  status: 'pending' | 'success' | 'failed' | 'expired';
  cookieCount?: number;
}

export interface LoginCheckResult {
  expired?: boolean;
  success: boolean;
  valid: boolean;
  checkedAt?: string;
  error?: string;
}

export interface Friend {
  name: string;
  douyin_id?: string;
  avatar_file?: string;
}

export interface FriendsListResult {
  success: boolean;
  users: Friend[];
}

export interface FriendsIdentifyResult {
  success: boolean;
  name?: string;
  douyin_id?: string;
  avatar_file?: string;
  error?: string;
}

export interface HistorySparkDaysResult {
  success: boolean;
  records: Array<{
    date: string;
    days: Record<string, number>;
    prev_days?: Record<string, number>;
  }>;
  sendRecords?: SendRecord[];
}

export interface LocalProfile {
  id: string;
  name: string;
  note: string;
  douyinId?: string;
  avatarFile?: string;
  paused?: boolean;
  createdAt: string;
  active: boolean;
  hasCookie: boolean;
}

export interface ScreenshotsListResult {
  success: boolean;
  files: Array<{
    name: string;
    size: number;
    mtime: string;
  }>;
  count: number;
}

export interface ScreenshotDataResult {
  success: boolean;
  data?: string;
  filename?: string;
  error?: string;
}

export interface EmailConfigLoadResult {
  success: boolean;
  exists: boolean;
  config?: {
    email: string;
    auth_code: string;
    smtp_host: string;
    smtp_port: number;
    smtp_use_ssl: boolean;
    alert_recipients: string[];
  } | null;
  error?: string;
}

export interface AppConfigLoadResult {
  success: boolean;
  exists: boolean;
  config?: {
    morningStart: number;
    morningEnd: number;
    eveningStart: number;
    eveningEnd: number;
    messageTemplate: string;
    autoStart: boolean;
  };
  error?: string;
}

export interface ElectronAPI {
  // Python 子进程管理
  pythonExec: (scriptPath: string, args: string[]) => Promise<any>;
  pythonKill: () => Promise<{ success: boolean }>;
  pythonStatus: () => Promise<{ running: boolean }>;

  // 登录相关
  authStartQrcode: () => Promise<LoginQrcodeResult>;
  authPollQrcodeStatus: () => Promise<LoginPollResult>;
  authImportCookie: (cookieJson: string) => Promise<{ success: boolean; cookieCount?: number; error?: string }>;
  authCheckStatus: () => Promise<LoginCheckResult>;
  authLogout: () => Promise<{ success: boolean }>;
  onLoginExpired: (callback: () => void) => () => void;

  // Cookie 管理
  cookieEncrypt: (text: string, secret: string) => Promise<{ success: boolean; data?: string; error?: string }>;
  cookieDecrypt: (encryptedText: string, secret: string) => Promise<{ success: boolean; data?: string; error?: string }>;
  cookieSave: () => Promise<{ success: boolean }>;
  cookieLoad: () => Promise<{ success: boolean; data: any }>;

  profilesList: () => Promise<{ success: boolean; profiles: LocalProfile[]; error?: string }>;
  profilesCreate: (name?: string) => Promise<{ success: boolean; profile?: LocalProfile; error?: string }>;
  profilesSwitch: (id: string) => Promise<{ success: boolean; profile?: LocalProfile; error?: string }>;
  profilesUpdate: (id: string, name: string, note: string) => Promise<{ success: boolean; profile?: LocalProfile; error?: string }>;
  profilesDelete: (id: string) => Promise<{ success: boolean; profile?: LocalProfile; error?: string }>;
  profilesExport: (id: string) => Promise<{ success: boolean; canceled?: boolean; path?: string; error?: string }>;
  profilesPause: (id: string, paused: boolean) => Promise<{ success: boolean; profile?: LocalProfile; error?: string }>;

  // 好友管理
  friendsList: () => Promise<FriendsListResult>;
  friendsAdd: (username: string) => Promise<{ success: boolean; error?: string }>;
  friendsRemove: (username: string) => Promise<{ success: boolean; error?: string }>;
  friendsUpdate: (payload: { name: string; newName?: string; douyin_id?: string }) => Promise<{ success: boolean; error?: string }>;
  friendsReorder: (names: string[]) => Promise<{ success: boolean; error?: string }>;
  friendsIdentify: (username: string) => Promise<FriendsIdentifyResult>;

  // 续火花
  sparkSend: (force?: boolean, users?: string[]) => Promise<SparkSendResult>;
  sparkStatus: () => Promise<SparkStatusResult>;
  sparkRefreshDays: (force?: boolean) => Promise<{ success: boolean; observedCount?: number; error?: string }>;
  sparkSchedulerStatus: () => Promise<{
    success: boolean;
    running: boolean;
    currentWindow: string | null;
    lastCheck: string | null;
    nextAction: string | null;
    task: {
      exists: boolean;
      state: string | null;
      enabled: boolean;
      nextRunTime: string | null;
      lastRunTime: string | null;
      lastResult: string | null;
    };
  }>;

  // 历史
  historySparkDays: () => Promise<HistorySparkDaysResult>;
  historyScreenshots: () => Promise<ScreenshotsListResult>;
  historyScreenshotData: (filename: string) => Promise<ScreenshotDataResult>;

  // 设置
  settingsLoadEmail: () => Promise<EmailConfigLoadResult>;
  settingsSaveEmail: (config: any) => Promise<{ success: boolean; error?: string }>;
  settingsLoadApp: () => Promise<AppConfigLoadResult>;
  settingsSaveApp: (config: any) => Promise<{ success: boolean; error?: string }>;
  sendTestEmail: (configJson: string) => Promise<{ success: boolean; sent?: boolean; error?: string }>;
  settingsGetAutoStart: () => Promise<{ success: boolean; enabled: boolean }>;
  settingsSetAutoStart: (enabled: boolean) => Promise<{ success: boolean; error?: string }>;
  settingsGetAutoStartPrompted: () => Promise<{ success: boolean; prompted: boolean }>;
  settingsPromptAutoStart: (accepted: boolean) => Promise<{ success: boolean; error?: string }>;
  onPromptAutoStart: (callback: () => void) => () => void;

  // 发送相关
  sendVideo: () => Promise<{ success: boolean; taskId: any }>;
  sendStatus: () => Promise<{ success: boolean; status: string }>;
  sendHistory: () => Promise<{ success: boolean; data: any[] }>;

  // 日志
  logGet: (lineCount?: number) => Promise<{ success: boolean; data: any[] }>;
  logClear: () => Promise<{ success: boolean }>;

  // 通用
  appVersion: () => Promise<{ success: boolean; version: string }>;
  appQuit: () => Promise<{ success: boolean }>;

  // 窗口控制
  windowMinimize: () => Promise<{ success: boolean }>;
  windowMaximize: () => Promise<{ success: boolean; maximized: boolean }>;
  windowCloseDialog: () => Promise<{ action: 'tray' | 'quit' | 'cancel' }>;
  windowIsMaximized: () => Promise<{ maximized: boolean }>;

  // 更新
  updateCheck: () => Promise<{
    hasUpdate: boolean;
    latestVersion: string;
    currentVersion: string;
    downloadUrl: string | null;
    releaseNotes: string | null;
    releaseUrl: string | null;
  }>;
  updateDownload: (downloadUrl: string) => Promise<{ success: boolean; error?: string }>;
}

declare global {
  interface Window {
    electronAPI: ElectronAPI;
  }
}
