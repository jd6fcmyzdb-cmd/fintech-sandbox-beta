import React, { useState, useMemo, useEffect, useRef } from 'react';
import {
  StyleSheet,
  Text,
  View,
  TouchableOpacity,
  ScrollView,
  SafeAreaView,
  ActivityIndicator,
  Platform,
  Alert,
  Modal,
  TextInput,
} from 'react-native';
import AsyncStorage from '@react-native-async-storage/async-storage';
import Slider from '@react-native-community/slider';
import * as ImagePicker from 'expo-image-picker';
import Constants from 'expo-constants';

// ==========================================
// 1. 기본 데이터 타입 정의
// ==========================================
interface StockItem {
  id: string;
  ticker: string;
  name: string;
  weight: number;
  sector: string;
  buyPrice: number;
  currentPrice: number;
  quantity?: number | null;
  registeredAt?: string;
  priceTime?: string | null;
  quoteError?: string | null;
  currency?: string | null;
  sourceCurrency?: string | null;
  fxRate?: number | null;
}

interface Portfolio {
  id: string;
  name: string;
  captureCount: number;
  isUploaded: boolean;
  stocks: StockItem[];
}

interface PortfolioState {
  portfolios: Portfolio[];
  selectedPortfolioId: string | null;
}

interface PracticalRuleParams {
  timing: number;      // 0(RSI 25 바닥) ~ 100(추세 돌파)
  splitCount: number;  // 1 ~ 5회
  takeProfit: number;  // 5% ~ 30%
  stopLoss: number;    // 3% ~ 15%
  safetyMode: number;  // 0(안전 모드: 200일선 아래 매매 정지) ~ 100(적극 모드: 상시 진입)
}

interface LeaderboardItem {
  id: string;
  author: string;
  title: string;
  targetTicker: string;
  summaryTag: string;
  forwardReturn: number; // 숫자형 (%)
  mdd: number;           // 숫자형 (%)
  winRate: number;       // 숫자형 (%)
  trackedDays: number;
  forks: number;
  likes: number;         // 하트 좋아요 수
  isLiked?: boolean;     // 내가 좋아요 눌렀는지 여부
}

interface DeployedRule {
  id: string;
  name: string;
  targets: string[];
  sliderSummary: string;
  forwardReturn: number;
  mdd: number;
  winRate: number;
  status: string;
  lastSignal: string;
  parameters: PracticalRuleParams;
  monitoredTargets: MonitoredTarget[];
  createdAt: string;
  updatedAt: string | null;
}

interface MonitoredTarget {
  ticker: string;
  name: string;
  referencePrice: number;
  currentPrice: number | null;
  currency: string | null;
  priceTime: string | null;
  checkedAt: string | null;
  quoteError: string | null;
  rsi14?: number | null;
}

interface SandboxEvent {
  id: number;
  ruleId: string;
  ticker: string;
  eventType: string;
  message: string;
  price: number;
  createdAt: string;
}

interface SandboxAuditLog {
  id: number;
  ruleId: string;
  ruleName: string;
  ticker: string;
  tickerName: string;
  signalType: string;
  decision: string;
  message: string;
  price: number | null;
  details: string;
  createdAt: string;
}

interface SandboxRuleResponse extends Omit<DeployedRule, 'targets'> {
  targets: MonitoredTarget[];
}

interface BacktestPoint {
  date: string;
  returnPct: number;
}

interface BacktestTrade {
  ticker: string;
  name: string;
  signalDate: string;
  entryDate: string;
  entryPrice: number;
  exitDate: string | null;
  exitPrice: number | null;
  exitReason: string;
  status: 'open' | 'closed';
  returnPct: number;
}

interface BacktestResult {
  startDate: string;
  endDate: string;
  actualStartDate: string;
  actualEndDate: string;
  tradingDays: number;
  totalReturn: number;
  mdd: number;
  benchmarkReturn: number;
  winRate: number | null;
  tradeCount: number;
  closedTradeCount: number;
  blockedEntryCount: number;
  equityCurve: BacktestPoint[];
  benchmarkCurve: BacktestPoint[];
  trades: BacktestTrade[];
  assumptions: string[];
}

// ==========================================
// 2. 초기 데이터 프리셋
// ==========================================
const STORAGE_KEYS = {
  PORTFOLIOS: '@fintech_portfolios_v1',
  SELECTED_PORT_ID: '@fintech_selected_port_id_v1',
  DEPLOYED_RULES: '@fintech_deployed_rules_v1',
  LEADERBOARD: '@fintech_leaderboard_v1',
};

const INITIAL_PORTFOLIOS: Portfolio[] = [
  {
    id: 'portfolio-1',
    name: '내 포트폴리오',
    captureCount: 0,
    isUploaded: false,
    stocks: [],
  },
];

const MARKET_CRISIS_PRESETS = [
  {
    id: 'rate_hike_2022',
    name: '2022 긴축 충격 & 금리 인상기',
    period: '2022.01 ~ 2022.12',
    startDate: '2022-01-03',
    endDate: '2022-12-30',
    desc: '가파른 금리 인상으로 기술주 및 성장주 중심의 연쇄 폭락',
  },
  {
    id: 'covid_2020',
    name: '2020 코로나 충격 & V자 반등',
    period: '2020.02 ~ 2020.08',
    startDate: '2020-02-19',
    endDate: '2020-08-31',
    desc: '단기 급락 후 유동성 공급으로 인한 역대급 V자 반등장',
  },
  {
    id: 'ai_rally_2023',
    name: '2023 AI 사이클 강세장',
    period: '2023.01 ~ 2023.11',
    startDate: '2023-01-03',
    endDate: '2023-11-30',
    desc: '반도체 및 빅테크 주도의 강력한 추세 상승장',
  },
  {
    id: 'trade_war_2018',
    name: '2018 미·중 무역분쟁 & 유동성 축소',
    period: '2018.01 ~ 2018.12',
    startDate: '2018-01-02',
    endDate: '2018-12-31',
    desc: '관세 갈등 및 경기 둔화 우려에 따른 변동성 장세',
  },
];

const INITIAL_LEADERBOARD: LeaderboardItem[] = [];

const SANDBOX_CHECK_SECONDS = 3600;
const SANDBOX_EVENT_CURSOR_KEY = '@fintech_sandbox_event_cursor_v1';
const API_SESSION_STORAGE_KEY = '@fintech_api_session_v1';
let apiSessionToken: string | null = null;

// ==========================================
// 3. 백엔드 연동 Service Layer (Vision Adapter)
// ==========================================
const getBackendUrl = () => {
  const configuredUrl = process.env.EXPO_PUBLIC_API_URL?.trim();
  if (configuredUrl) return configuredUrl.replace(/\/$/, '');

  const expoHost = Constants.expoConfig?.hostUri?.split(':')[0];
  const localApiPort = process.env.EXPO_PUBLIC_API_PORT?.trim() || '8002';
  if (Platform.OS === 'web' && typeof window !== 'undefined') {
    const { hostname, protocol, port, origin } = window.location;
    if (hostname === 'localhost' || hostname === '127.0.0.1') return `${protocol}//${hostname}:${localApiPort}`;
    if (port === '8081' || port === '8082') return `${protocol}//${hostname}:${localApiPort}`;
    return origin;
  }

  return expoHost ? `http://${expoHost}:${localApiPort}` : `http://localhost:${localApiPort}`;
};

const BACKEND_URL = getBackendUrl();

type PlatformInputProps = {
  value: string;
  onValueChange: (value: string) => void;
  placeholder?: string;
  inputType?: 'text' | 'number' | 'date';
  webStyle?: Record<string, unknown>;
  shareField?: boolean;
};

function PlatformInput({ value, onValueChange, placeholder, inputType = 'text', webStyle, shareField = false }: PlatformInputProps) {
  if (Platform.OS === 'web') {
    return React.createElement('input', {
      type: inputType,
      value,
      placeholder,
      onChange: (event: { target: { value: string } }) => onValueChange(event.target.value),
      style: webStyle || (shareField ? htmlShareInputStyle : htmlInputStyle),
    });
  }

  const keyboardType = inputType === 'number' ? 'decimal-pad' : 'default';
  return (
    <TextInput
      value={value}
      onChangeText={onValueChange}
      placeholder={placeholder}
      placeholderTextColor="#94a3b8"
      keyboardType={keyboardType}
      style={styles.platformInput}
      autoCapitalize={inputType === 'text' ? 'none' : 'sentences'}
    />
  );
}

type PlatformSliderProps = { value: number; minimumValue: number; maximumValue: number; step: number; onValueChange: (value: number) => void };

function PlatformSlider({ value, minimumValue, maximumValue, step, onValueChange }: PlatformSliderProps) {
  if (Platform.OS === 'web') {
    return React.createElement('input', {
      type: 'range', min: minimumValue, max: maximumValue, step, value,
      onChange: (event: { target: { value: string } }) => onValueChange(Number(event.target.value)),
      style: htmlRangeInputStyle,
    });
  }
  return (
    <Slider
      style={styles.platformSlider}
      minimumValue={minimumValue}
      maximumValue={maximumValue}
      step={step}
      value={value}
      onValueChange={onValueChange}
      minimumTrackTintColor="#2563eb"
      maximumTrackTintColor="#cbd5e1"
      thumbTintColor="#2563eb"
    />
  );
}

function showMessage(title: string, message: string) {
  if (Platform.OS === 'web' && typeof window !== 'undefined') window.alert(`${title}\n${message}`);
  else Alert.alert(title, message);
}

function alert(message: string) {
  showMessage('안내', message);
}

function confirmAction(title: string, message: string, action: () => void) {
  if (Platform.OS === 'web' && typeof window !== 'undefined') {
    if (window.confirm(message)) action();
    return;
  }
  Alert.alert(title, message, [
    { text: '취소', style: 'cancel' },
    { text: '삭제', style: 'destructive', onPress: action },
  ]);
}

async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${BACKEND_URL}${path}`, {
    ...init,
    headers: {
      'Content-Type': 'application/json',
      ...(apiSessionToken ? { Authorization: `Bearer ${apiSessionToken}` } : {}),
      ...init?.headers,
    },
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new Error(`API ${response.status}: ${detail}`);
  }
  return response.json() as Promise<T>;
}

async function sandboxRequest<T>(path: string, init?: RequestInit): Promise<T> {
  return apiRequest<T>(`/api/sandbox${path}`, init);
}

function fromSandboxApi(rule: SandboxRuleResponse): DeployedRule {
  return {
    ...rule,
    targets: rule.targets.map((target: MonitoredTarget) => target.ticker),
    monitoredTargets: rule.targets,
  };
}

function formatMonitorInterval(seconds: number): string {
  if (seconds >= 3600 && seconds % 3600 === 0) return `${seconds / 3600}시간`;
  if (seconds >= 60 && seconds % 60 === 0) return `${seconds / 60}분`;
  return `${seconds}초`;
}

function notifySandboxEvent(event: SandboxEvent): void {
  const title = event.eventType === 'test'
    ? '알림 테스트'
    : event.eventType === 'take_profit'
    ? '샌드박스 익절 조건'
    : event.eventType === 'stop_loss'
      ? '샌드박스 손절 조건'
      : '샌드박스 진입 조건';

  if (Platform.OS === 'web' && typeof window !== 'undefined' && 'Notification' in window) {
    if (window.Notification.permission === 'granted') {
      new window.Notification(title, { body: event.message });
      return;
    }
  } else if (Platform.OS !== 'web') {
    Alert.alert(title, event.message);
  }
}

const VisionService = {
  async parsePortfolioImage(base64Data: string, isSequentialUpdate: boolean): Promise<StockItem[]> {
    try {
      console.log('백엔드 Vision OCR 요청 전송 중...');
      const response = await fetch(`${BACKEND_URL}/api/portfolio/ocr`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(apiSessionToken ? { Authorization: `Bearer ${apiSessionToken}` } : {}),
        },
        body: JSON.stringify({
          base64Image: base64Data,
          mimeType: 'image/jpeg',
        }),
      });

      if (!response.ok) {
        const errorText = await response.text();
        throw new Error(`서버 응답 오류 (${response.status}): ${errorText}`);
      }

      const data: StockItem[] = await response.json();
      console.log('Gemini Vision 파싱 성공 결과:', data);
      return data;
    } catch (err) {
      console.error('백엔드 API 호출 실패:', err);
      throw err;
    }
  },
};

// ==========================================
// 4. 시뮬레이션 인터랙티브 SVG 차트 컴포넌트
// ==========================================
interface ChartProps {
  result: BacktestResult | null;
}

const SimulationChart: React.FC<ChartProps> = ({ result }) => {
  const chartHeight = 160;
  const chartWidth = 500;
  const padding = 20;

  const { strategyPath, strategyArea, benchmarkPath, minVal, maxVal, zeroY } = useMemo(() => {
    const strategyValues = result?.equityCurve.map((point) => point.returnPct) ?? [];
    const benchmarkValues = result?.benchmarkCurve.map((point) => point.returnPct) ?? [];
    const allValues = [...strategyValues, ...benchmarkValues, 0];
    const computedMin = Math.min(...allValues) - 2;
    const computedMax = Math.max(...allValues) + 2;

    const getX = (idx: number, count: number) => padding + (idx / Math.max(1, count - 1)) * (chartWidth - padding * 2);
    const getY = (val: number) => {
      const normalized = (val - computedMin) / (computedMax - computedMin || 1);
      return chartHeight - padding - normalized * (chartHeight - padding * 2);
    };
    const toPath = (points: number[]) => points.map((value, index) =>
      `${index === 0 ? 'M' : 'L'} ${getX(index, points.length)} ${getY(value)}`
    ).join(' ');
    const strategyD = toPath(strategyValues);
    const benchmarkD = toPath(benchmarkValues);
    const baselineY = getY(0);
    const areaD = strategyValues.length > 1
      ? `${strategyD} L ${getX(strategyValues.length - 1, strategyValues.length)} ${baselineY} L ${getX(0, strategyValues.length)} ${baselineY} Z`
      : '';

    return {
      strategyPath: strategyD,
      strategyArea: areaD,
      benchmarkPath: benchmarkD,
      minVal: computedMin,
      maxVal: computedMax,
      zeroY: baselineY,
    };
  }, [result]);

  const totalReturn = result?.totalReturn ?? 0;
  const benchmarkReturn = result?.benchmarkReturn ?? 0;

  return (
    <View style={chartStyles.chartContainer}>
      <View style={chartStyles.legendRow}>
        <View style={chartStyles.legendItem}>
          <View style={[chartStyles.legendDot, { backgroundColor: '#2563eb' }]} />
          <Text style={chartStyles.legendText}>전략 ({result ? `${totalReturn > 0 ? '+' : ''}${totalReturn.toFixed(1)}%` : '실행 전'})</Text>
        </View>
        <View style={chartStyles.legendItem}>
          <View style={[chartStyles.legendLineDashed]} />
          <Text style={chartStyles.legendText}>벤치마크 ({result ? `${benchmarkReturn > 0 ? '+' : ''}${benchmarkReturn.toFixed(1)}%` : '실행 전'})</Text>
        </View>
      </View>

      <svg
        viewBox={`0 0 ${chartWidth} ${chartHeight}`}
        style={{ width: '100%', height: 160, overflow: 'visible' }}
      >
        <defs>
          <linearGradient id="stratGradient" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#2563eb" stopOpacity="0.28" />
            <stop offset="100%" stopColor="#2563eb" stopOpacity="0.0" />
          </linearGradient>
        </defs>

        <line
          x1={padding}
          y1={zeroY}
          x2={chartWidth - padding}
          y2={zeroY}
          stroke="#cbd5e1"
          strokeDasharray="3 3"
          strokeWidth="1"
        />
        <text
          x={padding - 4}
          y={zeroY + 3}
          fill="#94a3b8"
          fontSize="9"
          textAnchor="end"
        >
          0%
        </text>

        {result ? <>
          <path d={strategyArea} fill="url(#stratGradient)" />
          <path d={benchmarkPath} fill="none" stroke="#94a3b8" strokeWidth="1.5" strokeDasharray="4 3" />
          <path d={strategyPath} fill="none" stroke="#2563eb" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
          <circle cx={chartWidth - padding} cy={chartHeight - padding - ((totalReturn - minVal) / (maxVal - minVal || 1)) * (chartHeight - padding * 2)} r="4" fill="#2563eb" />
        </> : <text x={chartWidth / 2} y={chartHeight / 2} fill="#94a3b8" fontSize="12" textAnchor="middle">백테스트를 실행하면 실제 시세 곡선이 표시됩니다.</text>}
      </svg>

      <View style={chartStyles.chartFooter}>
        <Text style={chartStyles.chartFooterText}>{result ? `데이터: ${result.actualStartDate} ~ ${result.actualEndDate}` : '과거 일봉 데이터 기반'}</Text>
        <Text style={chartStyles.chartFooterText}>{result ? `거래일 ${result.tradingDays}일` : 'Yahoo Finance'}</Text>
      </View>
    </View>
  );
};

const chartStyles = StyleSheet.create({
  chartContainer: {
    backgroundColor: '#ffffff',
    borderRadius: 8,
    borderWidth: 1,
    borderColor: '#e2e8f0',
    padding: 12,
    marginVertical: 10,
  },
  legendRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 8,
    paddingHorizontal: 4,
  },
  legendItem: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  legendDot: {
    width: 8,
    height: 8,
    borderRadius: 4,
  },
  legendLineDashed: {
    width: 14,
    height: 2,
    borderBottomWidth: 2,
    borderBottomColor: '#94a3b8',
    borderStyle: 'dashed',
  },
  legendText: {
    fontSize: 11,
    color: '#64748b',
    fontWeight: '600',
  },
  chartFooter: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    marginTop: 6,
    paddingHorizontal: 4,
  },
  chartFooterText: {
    fontSize: 10,
    color: '#94a3b8',
  },
});

// ==========================================
// 5. 메인 앱 컴포넌트
// ==========================================
export default function App() {
  const [isHydrated, setIsHydrated] = useState(false);
  const [authReady, setAuthReady] = useState(false);
  const [authRequired, setAuthRequired] = useState(false);
  const [isAuthenticated, setIsAuthenticated] = useState(false);
  const [portfolioSyncReady, setPortfolioSyncReady] = useState(false);
  const [portfolioSyncError, setPortfolioSyncError] = useState('');
  const [loginPassword, setLoginPassword] = useState('');
  const [loginError, setLoginError] = useState('');
  const [isLoggingIn, setIsLoggingIn] = useState(false);
  const [activeTab, setActiveTab] = useState<'onboard' | 'builder' | 'sandbox' | 'social'>('onboard');

  useEffect(() => {
    let active = true;
    const restoreSession = async () => {
      try {
        const configResponse = await fetch(`${BACKEND_URL}/api/auth/config`);
        if (!configResponse.ok) throw new Error('인증 설정을 확인할 수 없습니다.');
        const config = await configResponse.json() as { required: boolean };
        if (!active) return;
        setAuthRequired(config.required);
        if (!config.required) {
          setIsAuthenticated(true);
          setAuthReady(true);
          return;
        }

        const savedToken = await AsyncStorage.getItem(API_SESSION_STORAGE_KEY);
        if (savedToken) {
          const sessionResponse = await fetch(`${BACKEND_URL}/api/auth/session`, {
            headers: { Authorization: `Bearer ${savedToken}` },
          });
          if (sessionResponse.ok) {
            apiSessionToken = savedToken;
            if (active) setIsAuthenticated(true);
          } else {
            await AsyncStorage.removeItem(API_SESSION_STORAGE_KEY);
          }
        }
      } catch (error) {
        if (active) {
          setAuthRequired(true);
          setLoginError(error instanceof Error ? error.message : '인증 서버에 연결할 수 없습니다.');
        }
      } finally {
        if (active) setAuthReady(true);
      }
    };
    void restoreSession();
    return () => { active = false; };
  }, []);

  const handlePrivateLogin = async () => {
    if (!loginPassword.trim() || isLoggingIn) return;
    setIsLoggingIn(true);
    setLoginError('');
    try {
      const response = await fetch(`${BACKEND_URL}/api/auth/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ password: loginPassword }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || '로그인에 실패했습니다.');
      if (result.accessToken) {
        apiSessionToken = result.accessToken;
        await AsyncStorage.setItem(API_SESSION_STORAGE_KEY, result.accessToken);
      }
      setPortfolioSyncReady(false);
      setLoginPassword('');
      setIsAuthenticated(true);
    } catch (error) {
      setLoginError(error instanceof Error ? error.message : '로그인에 실패했습니다.');
    } finally {
      setIsLoggingIn(false);
    }
  };

  const handlePrivateLogout = async () => {
    apiSessionToken = null;
    await AsyncStorage.removeItem(API_SESSION_STORAGE_KEY);
    setPortfolioSyncReady(false);
    setIsAuthenticated(false);
    setLoginError('');
  };

  // --- 1. 다중 포트폴리오 상태 ---
  const [portfolios, setPortfolios] = useState<Portfolio[]>(INITIAL_PORTFOLIOS);
  const [selectedPortfolioId, setSelectedPortfolioId] = useState<string>('portfolio-1');
  const [isOcrProcessing, setIsOcrProcessing] = useState<boolean>(false);

  const currentPortfolio = useMemo(() => {
    return portfolios.find((p) => p.id === selectedPortfolioId) || portfolios[0];
  }, [portfolios, selectedPortfolioId]);

  // 직접 수정 / 추가 폼 상태
  const [editingId, setEditingId] = useState<string | null>(null);
  const [isAddingNew, setIsAddingNew] = useState(false);
  const [formName, setFormName] = useState('');
  const [formTicker, setFormTicker] = useState('');
  const [formWeight, setFormWeight] = useState('');
  const [formBuyPrice, setFormBuyPrice] = useState('');
  const [formQuantity, setFormQuantity] = useState('');
  const [isSavingStock, setIsSavingStock] = useState(false);
  const [isRefreshingPortfolio, setIsRefreshingPortfolio] = useState(false);
  const [showPortfolioNameDialog, setShowPortfolioNameDialog] = useState(false);
  const [portfolioNameDraft, setPortfolioNameDraft] = useState('');

  // --- 2. 룰 빌더 상태 & 포트폴리오 엄격 연동 ---
  const [builderPortfolioId, setBuilderPortfolioId] = useState<string>('portfolio-1');

  // 룰 빌더가 바라보고 있는 포트폴리오 객체
  const linkedPortfolio = useMemo(() => {
    return portfolios.find((p) => p.id === builderPortfolioId) || currentPortfolio;
  }, [portfolios, builderPortfolioId, currentPortfolio]);

  // 해당 포트폴리오 내의 실제 매매 가능한 종목 객체 배열 (CASH 제외)
  const tradeableStockList = useMemo(() => {
    if (!linkedPortfolio || !linkedPortfolio.stocks) return [];
    return linkedPortfolio.stocks.filter(
      (s) => s.ticker.toUpperCase() !== 'CASH' && !s.sector.includes('현금')
    );
  }, [linkedPortfolio]);

  // 선택된 종목 티커 배열 (하드코딩 초기값 없이 비워둠)
  const [selectedStocks, setSelectedStocks] = useState<string[]>([]);

  // 연동된 포트폴리오가 변경되거나 종목 목록이 변경되면 실제 존재하는 종목만 남기거나 첫 번째 종목 자동 선택
  useEffect(() => {
    const validSelected = selectedStocks.filter((ticker) =>
      tradeableStockList.some((stock) => stock.ticker === ticker)
    );
    const nextSelection = validSelected.length > 0
      ? validSelected
      : tradeableStockList.length > 0 ? [tradeableStockList[0].ticker] : [];
    if (nextSelection.length === selectedStocks.length && nextSelection.every((ticker, index) => ticker === selectedStocks[index])) return;
    const timer = setTimeout(() => setSelectedStocks(nextSelection), 0);
    return () => clearTimeout(timer);
  }, [tradeableStockList, selectedStocks]);

  const [rules, setRules] = useState<PracticalRuleParams>({
    timing: 35,
    splitCount: 3,
    takeProfit: 12,
    stopLoss: 6,
    safetyMode: 25,
  });

  const [currentPreset, setCurrentPreset] = useState<string>('balanced');

  const [expandedDetails, setExpandedDetails] = useState<{ [key: string]: boolean }>({
    timing: false,
    splitCount: false,
    takeProfit: false,
    stopLoss: false,
    safetyMode: false,
  });

  const toggleDetail = (key: string) => {
    setExpandedDetails((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const invalidateBacktest = () => {
    backtestRequestId.current += 1;
    setBacktestResult(null);
    setBacktestError('');
    setBacktestLoading(false);
  };

  // 기간 설정
  const [dateMode, setDateMode] = useState<'preset' | 'custom'>('custom');
  const [customRange, setCustomRange] = useState<'3M' | '6M' | '1Y' | '3Y' | 'ALL'>('1Y');
  const [startDate, setStartDate] = useState(MARKET_CRISIS_PRESETS[0].startDate);
  const [endDate, setEndDate] = useState(MARKET_CRISIS_PRESETS[0].endDate);

  // 역사적 예시 장 아코디언 상태
  const [isPresetOpen, setIsPresetOpen] = useState(false);
  const [selectedPreset, setSelectedPreset] = useState(MARKET_CRISIS_PRESETS[0]);
  const [backtestResult, setBacktestResult] = useState<BacktestResult | null>(null);
  const [backtestLoading, setBacktestLoading] = useState(false);
  const [backtestError, setBacktestError] = useState('');
  const backtestRequestId = useRef(0);

  // --- 3. 샌드박스 상태 ---
  const [deployedRules, setDeployedRules] = useState<DeployedRule[]>([]);
  const [sandboxEvents, setSandboxEvents] = useState<SandboxEvent[]>([]);
  const [sandboxAuditLogs, setSandboxAuditLogs] = useState<SandboxAuditLog[]>([]);
  const [monitorConnected, setMonitorConnected] = useState(false);
  const [monitorError, setMonitorError] = useState('');
  const [monitorPollSeconds, setMonitorPollSeconds] = useState(SANDBOX_CHECK_SECONDS);
  const [browserNotificationPermission, setBrowserNotificationPermission] = useState<NotificationPermission | 'unsupported'>(() => {
    if (Platform.OS !== 'web') return 'default';
    if (typeof window === 'undefined' || !('Notification' in window)) return 'unsupported';
    return window.Notification.permission;
  });
  const lastSandboxEventId = useRef(0);
  const notifiedSandboxEventIds = useRef<Set<number>>(new Set());
  const isSandboxPolling = useRef(false);

  // --- 4. 랭킹 탭 상태 ---
  const [leaderboard, setLeaderboard] = useState<LeaderboardItem[]>(INITIAL_LEADERBOARD);
  const [rankSortBy, setRankSortBy] = useState<'return' | 'balanced' | 'likes'>('balanced');
  const [selectedSandboxToShare, setSelectedSandboxToShare] = useState<string>('');
  const [shareComment, setShareComment] = useState<string>('');

  // ==========================================
  // 6. AsyncStorage 초기화 및 자동 동기화 훅
  // ==========================================
  useEffect(() => {
    const hydrateData = async () => {
      try {
        const [savedPorts, savedPortId, savedLeaderboard] = await Promise.all([
          AsyncStorage.getItem(STORAGE_KEYS.PORTFOLIOS),
          AsyncStorage.getItem(STORAGE_KEYS.SELECTED_PORT_ID),
          AsyncStorage.getItem(STORAGE_KEYS.LEADERBOARD),
        ]);

        if (savedPorts) setPortfolios(JSON.parse(savedPorts));
        if (savedPortId) {
          setSelectedPortfolioId(savedPortId);
          setBuilderPortfolioId(savedPortId);
        }
        if (savedLeaderboard) {
          const savedItems = JSON.parse(savedLeaderboard) as LeaderboardItem[];
          setLeaderboard(savedItems.filter((item) => item.id !== 'rule-01' && item.id !== 'rule-02'));
        }
      } catch (err) {
        console.warn('AsyncStorage 불러오기 실패:', err);
      } finally {
        setIsHydrated(true);
      }
    };
    hydrateData();
  }, []);

  useEffect(() => {
    if (!isHydrated || !isAuthenticated) return;
    let active = true;
    const syncPortfolioFromServer = async () => {
      try {
        const remoteState = await apiRequest<PortfolioState>('/api/portfolio');
        if (!active) return;
        if (remoteState.portfolios.length > 0) {
          const selectedId = remoteState.portfolios.some((item) => item.id === remoteState.selectedPortfolioId)
            ? remoteState.selectedPortfolioId as string
            : remoteState.portfolios[0].id;
          setPortfolios(remoteState.portfolios);
          setSelectedPortfolioId(selectedId);
          setBuilderPortfolioId(selectedId);
        } else {
          const [savedPorts, savedPortId] = await Promise.all([
            AsyncStorage.getItem(STORAGE_KEYS.PORTFOLIOS),
            AsyncStorage.getItem(STORAGE_KEYS.SELECTED_PORT_ID),
          ]);
          const localPortfolios = savedPorts ? JSON.parse(savedPorts) as Portfolio[] : INITIAL_PORTFOLIOS;
          const selectedId = localPortfolios.some((item) => item.id === savedPortId)
            ? savedPortId as string
            : localPortfolios[0].id;
          await apiRequest<PortfolioState>('/api/portfolio', {
            method: 'PUT',
            body: JSON.stringify({ portfolios: localPortfolios, selectedPortfolioId: selectedId }),
          });
          if (!active) return;
          setPortfolios(localPortfolios);
          setSelectedPortfolioId(selectedId);
          setBuilderPortfolioId(selectedId);
        }
        setPortfolioSyncError('');
      } catch (error) {
        if (active) setPortfolioSyncError(error instanceof Error ? error.message : '포트폴리오 동기화 실패');
      } finally {
        if (active) setPortfolioSyncReady(true);
      }
    };
    void syncPortfolioFromServer();
    return () => { active = false; };
  }, [isHydrated, isAuthenticated]);

  useEffect(() => {
    if (!isHydrated) return;
    AsyncStorage.setItem(STORAGE_KEYS.PORTFOLIOS, JSON.stringify(portfolios));
  }, [portfolios, isHydrated]);

  useEffect(() => {
    if (!isHydrated) return;
    AsyncStorage.setItem(STORAGE_KEYS.SELECTED_PORT_ID, selectedPortfolioId);
  }, [selectedPortfolioId, isHydrated]);

  useEffect(() => {
    if (!isHydrated || !isAuthenticated || !portfolioSyncReady) return;
    const timer = setTimeout(() => {
      void apiRequest<PortfolioState>('/api/portfolio', {
        method: 'PUT',
        body: JSON.stringify({ portfolios, selectedPortfolioId }),
      }).then(() => setPortfolioSyncError('')).catch((error) => {
        setPortfolioSyncError(error instanceof Error ? error.message : '포트폴리오 저장 실패');
      });
    }, 250);
    return () => clearTimeout(timer);
  }, [portfolios, selectedPortfolioId, isHydrated, isAuthenticated, portfolioSyncReady]);

  useEffect(() => {
    if (!isHydrated || !isAuthenticated) return;
    let active = true;

    const syncSandbox = async () => {
      if (isSandboxPolling.current) return;
      isSandboxPolling.current = true;
      try {
        const [apiRules, config, remotePortfolio] = await Promise.all([
          sandboxRequest<SandboxRuleResponse[]>('/rules'),
          sandboxRequest<{ pollSeconds: number }>('/config'),
          apiRequest<PortfolioState>('/api/portfolio'),
        ]);
        if (!active) return;
        setDeployedRules(apiRules.map(fromSandboxApi));
        setMonitorPollSeconds(config.pollSeconds);
        if (remotePortfolio.portfolios.length > 0) {
          const remoteById = new Map(remotePortfolio.portfolios.map((portfolio) => [portfolio.id, portfolio]));
          setPortfolios((local) => local.map((portfolio) => {
            const remote = remoteById.get(portfolio.id);
            if (!remote) return portfolio;
            const remoteStocksById = new Map(remote.stocks.map((stock) => [stock.id, stock]));
            return {
              ...portfolio,
              stocks: portfolio.stocks.map((stock) => {
                const updated = remoteStocksById.get(stock.id);
                if (!updated) return stock;
                return {
                  ...stock,
                  currentPrice: updated.currentPrice,
                  quantity: updated.quantity,
                  priceTime: updated.priceTime,
                  quoteError: updated.quoteError,
                  currency: updated.currency,
                  sourceCurrency: updated.sourceCurrency,
                  fxRate: updated.fxRate,
                };
              }),
            };
          }));
        }
        setMonitorConnected(true);
        setMonitorError('');

        if (lastSandboxEventId.current === 0) {
          const savedCursor = await AsyncStorage.getItem(SANDBOX_EVENT_CURSOR_KEY);
          lastSandboxEventId.current = Number(savedCursor || 0);
        }
        const newEvents = await sandboxRequest<SandboxEvent[]>(
          `/events?after_id=${lastSandboxEventId.current}&limit=100`
        );
        if (newEvents.length > 0) {
          setSandboxEvents((previous) => [...newEvents, ...previous.filter((item) => !newEvents.some((event) => event.id === item.id))].slice(0, 30));
          newEvents.forEach((event) => {
            if (!notifiedSandboxEventIds.current.has(event.id)) notifySandboxEvent(event);
            notifiedSandboxEventIds.current.add(event.id);
          });
          lastSandboxEventId.current = newEvents[newEvents.length - 1].id;
          await AsyncStorage.setItem(SANDBOX_EVENT_CURSOR_KEY, String(lastSandboxEventId.current));
        }
        const auditLogs = await sandboxRequest<SandboxAuditLog[]>('/audit?limit=50');
        if (active) setSandboxAuditLogs(auditLogs);
      } catch (error) {
        if (active) {
          setMonitorConnected(false);
          setMonitorError(error instanceof Error ? error.message : String(error));
        }
      } finally {
        isSandboxPolling.current = false;
      }
    };

    void syncSandbox();
    const timer = setInterval(() => void syncSandbox(), 10_000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [isHydrated, isAuthenticated]);

  useEffect(() => {
    if (!isHydrated) return;
    AsyncStorage.setItem(STORAGE_KEYS.LEADERBOARD, JSON.stringify(leaderboard));
  }, [leaderboard, isHydrated]);

  // ==========================================
  // 7. 포트폴리오 관리 & Vision 업로드 핸들러
  // ==========================================
  const upsertStockList = (prevStocks: StockItem[], incomingStocks: StockItem[]): StockItem[] => {
    let updated = [...prevStocks];
    incomingStocks.forEach((incoming) => {
      const existingIdx = updated.findIndex(
        (s) => s.ticker.toUpperCase() === incoming.ticker.toUpperCase() || s.name.trim() === incoming.name.trim()
      );
      if (existingIdx !== -1) {
        const existing = updated[existingIdx];
        if (
          existing.weight === incoming.weight &&
          existing.buyPrice === incoming.buyPrice &&
          existing.currentPrice === incoming.currentPrice
        ) {
          return;
        }
        updated[existingIdx] = {
          ...existing,
          weight: incoming.weight,
          buyPrice: incoming.buyPrice,
          currentPrice: incoming.currentPrice || existing.currentPrice,
          quantity: incoming.quantity ?? existing.quantity,
          registeredAt: existing.registeredAt || incoming.registeredAt,
          priceTime: incoming.priceTime ?? existing.priceTime,
          quoteError: incoming.quoteError ?? null,
          currency: incoming.currency ?? existing.currency,
          sourceCurrency: incoming.sourceCurrency ?? existing.sourceCurrency,
          fxRate: incoming.fxRate ?? existing.fxRate,
        };
      } else {
        updated.push(incoming);
      }
    });
    return updated;
  };

  const handlePickAndAnalyzeImage = async (isSequentialUpdate: boolean = false) => {
    try {
      const permissionResult = await ImagePicker.requestMediaLibraryPermissionsAsync();
      if (!permissionResult.granted) {
      alert('포트폴리오 스크린샷 인식을 위해 사진 보관함 접근 권한이 필요합니다.');
        return;
      }

      const pickerResult = await ImagePicker.launchImageLibraryAsync({
        mediaTypes: ImagePicker.MediaTypeOptions.Images,
        allowsEditing: false,
        quality: 0.8,
        base64: true,
      });

      if (pickerResult.canceled || !pickerResult.assets || pickerResult.assets.length === 0) {
        return;
      }

      const asset = pickerResult.assets[0];
      setIsOcrProcessing(true);

      const parsedStocks = await VisionService.parsePortfolioImage(asset.base64 || '', isSequentialUpdate);
      const quoteResults = await Promise.all(parsedStocks.map(async (stock) => {
        if (stock.ticker === 'CASH') return { ...stock, registeredAt: new Date().toISOString() };
        try {
          const quote = await apiRequest<{
            price: number; priceTime: string | null; currency: string | null;
            sourceCurrency: string | null; fxRate: number | null;
          }>(`/api/market/quote/${encodeURIComponent(stock.ticker)}`);
          return {
            ...stock,
            currentPrice: quote.price,
            buyPrice: stock.buyPrice > 0
              ? stock.buyPrice * (quote.sourceCurrency === 'USD' ? quote.fxRate || 1 : 1)
              : quote.price,
            registeredAt: new Date().toISOString(),
            priceTime: quote.priceTime,
            currency: quote.currency,
            sourceCurrency: quote.sourceCurrency,
            fxRate: quote.fxRate,
            quoteError: null,
          };
        } catch (error) {
          return {
            ...stock,
            registeredAt: new Date().toISOString(),
            quoteError: error instanceof Error ? error.message : '시세 확인 실패',
          };
        }
      }));
      const rejectedStocks = quoteResults.filter((stock) => stock.ticker !== 'CASH' && stock.quoteError);
      const quotedStocks = quoteResults.filter((stock) => stock.ticker === 'CASH' || !stock.quoteError);

      if (quotedStocks.length > 0) {
        setPortfolios((prev) =>
          prev.map((p) =>
            p.id === selectedPortfolioId
              ? {
                  ...p,
                  isUploaded: true,
                  captureCount: p.captureCount + 1,
                  stocks: upsertStockList(p.stocks, quotedStocks),
                }
              : p
          )
        );
      }

      if (isSequentialUpdate || rejectedStocks.length > 0 || quotedStocks.length === 0) {
        const acceptedMessage = quotedStocks.length > 0
          ? `시세 확인된 ${quotedStocks.length}개를 등록했습니다.`
          : '등록 가능한 종목이 없습니다.';
        const rejectedMessage = rejectedStocks.length > 0
          ? `\n시세를 확인할 수 없어 제외: ${rejectedStocks.map((stock) => `${stock.name}(${stock.ticker})`).join(', ')}`
          : '';
        alert(`${acceptedMessage}${rejectedMessage}`);
      }
    } catch (error) {
      console.error('Vision Parsing Error:', error);
      const message = error instanceof Error ? error.message : String(error);
      const isServerResponse = message.startsWith('서버 응답 오류');
      const isNetworkError = error instanceof TypeError;
      const explanation = isServerResponse
        ? '백엔드 서버에는 연결됐지만 이미지 분석 요청을 처리하지 못했습니다.'
        : isNetworkError
          ? '백엔드 서버에 연결할 수 없습니다.'
          : '이미지 분석 중 오류가 발생했습니다.';
      alert(`${explanation}\n주소: ${BACKEND_URL}\n${message}`);
    } finally {
      setIsOcrProcessing(false);
    }
  };

  const handleCreatePortfolio = () => {
    if (Platform.OS !== 'web') {
      setPortfolioNameDraft(`포트폴리오 ${portfolios.length + 1}`);
      setShowPortfolioNameDialog(true);
      return;
    }
    const newName = window.prompt('새 포트폴리오의 이름을 입력하세요:', `포트폴리오 ${portfolios.length + 1}`);
    if (newName) createPortfolioNamed(newName);
  };

  const createPortfolioNamed = (newName: string) => {
    if (!newName || !newName.trim()) return;
    const newPort: Portfolio = {
      id: `portfolio-${Date.now()}`,
      name: newName.trim(),
      captureCount: 0,
      isUploaded: false,
      stocks: [],
    };
    setPortfolios([...portfolios, newPort]);
    setSelectedPortfolioId(newPort.id);
    setBuilderPortfolioId(newPort.id);
  };

  const handleDeletePortfolio = (id: string, name: string) => {
    if (portfolios.length <= 1) {
      alert('최소 1개의 포트폴리오는 유지되어야 합니다.');
      return;
    }
    confirmAction('포트폴리오 삭제', `[${name}] 포트폴리오를 삭제하시겠습니까?`, () => {
      const remaining = portfolios.filter((p) => p.id !== id);
      setPortfolios(remaining);
      setSelectedPortfolioId(remaining[0].id);
      if (builderPortfolioId === id) {
        setBuilderPortfolioId(remaining[0].id);
      }
    });
  };

  const handleStartEdit = (item: StockItem) => {
    setEditingId(item.id);
    setIsAddingNew(false);
    setFormName(item.name);
    setFormTicker(item.ticker);
    setFormWeight(String(item.weight));
    setFormBuyPrice(String(item.buyPrice));
    setFormQuantity(item.quantity != null ? String(item.quantity) : '');
  };

  const handleStartAdd = () => {
    setIsAddingNew(true);
    setEditingId(null);
    setFormName('');
    setFormTicker('');
    setFormWeight('10');
    setFormBuyPrice('');
    setFormQuantity('');
  };

  const handleSaveForm = async () => {
    if (!formName.trim() || !formTicker.trim()) {
      showMessage('입력 확인', '종목명과 티커를 입력해주세요.');
      return;
    }
    if (isSavingStock) return;
    const weightNum = parseFloat(formWeight) || 0;
    const buyPriceNum = parseFloat(formBuyPrice) || 0;
    const targetTicker = formTicker.trim().toUpperCase();
    const targetName = formName.trim();

    setIsSavingStock(true);
    let quote: {
      price: number; priceTime: string | null; currency: string | null;
      sourceCurrency: string | null; fxRate: number | null;
    } | null = null;
    try {
      if (targetTicker !== 'CASH') {
        quote = await apiRequest<{
          price: number; priceTime: string | null; currency: string | null;
          sourceCurrency: string | null; fxRate: number | null;
        }>(`/api/market/quote/${encodeURIComponent(targetTicker)}`);
      }
    } catch (error) {
      showMessage('시세 확인 실패', `서버에서 ${targetTicker}의 현재가를 확인하지 못해 등록을 보류했습니다.\n${error instanceof Error ? error.message : String(error)}`);
      setIsSavingStock(false);
      return;
    }
    const currentPriceNum = quote?.price ?? 1;
    const registeredAt = new Date().toISOString();

    setPortfolios((prev) =>
      prev.map((p) => {
        if (p.id !== selectedPortfolioId) return p;
        if (isAddingNew) {
          const incoming: StockItem = {
            id: `manual-${Date.now()}`,
            name: targetName,
            ticker: targetTicker,
            weight: weightNum,
            quantity: parseFloat(formQuantity) || null,
            sector: '직접등록 자산',
            buyPrice: buyPriceNum > 0 ? buyPriceNum : currentPriceNum,
            currentPrice: currentPriceNum,
            registeredAt,
            priceTime: quote?.priceTime ?? registeredAt,
            quoteError: null,
            currency: quote?.currency ?? 'KRW',
            sourceCurrency: quote?.sourceCurrency ?? 'KRW',
            fxRate: quote?.fxRate ?? 1,
          };
          return { ...p, stocks: upsertStockList(p.stocks, [incoming]) };
        } else if (editingId) {
          return {
            ...p,
            stocks: p.stocks.map((item) =>
              item.id === editingId
                ? {
                    ...item,
                    name: targetName,
                    ticker: targetTicker,
                    weight: weightNum,
                    quantity: parseFloat(formQuantity) || null,
                    buyPrice: buyPriceNum,
                    currentPrice: currentPriceNum,
                    priceTime: quote?.priceTime ?? item.priceTime,
                    quoteError: null,
                    currency: quote?.currency ?? item.currency,
                    sourceCurrency: quote?.sourceCurrency ?? item.sourceCurrency,
                    fxRate: quote?.fxRate ?? item.fxRate,
                  }
                : item
            ),
          };
        }
        return p;
      })
    );
    setEditingId(null);
    setIsAddingNew(false);
    setIsSavingStock(false);
  };

  const handleDeleteStockItem = (id: string, name: string) => {
    confirmAction('종목 삭제', `[${name}] 자산을 삭제하시겠습니까?`, () => {
      setPortfolios((prev) =>
        prev.map((p) =>
          p.id === selectedPortfolioId ? { ...p, stocks: p.stocks.filter((s) => s.id !== id) } : p
        )
      );
    });
  };

  const handleRefreshPortfolioPrices = async () => {
    if (isRefreshingPortfolio) return;
    setIsRefreshingPortfolio(true);
    try {
      const remoteState = await apiRequest<PortfolioState>('/api/portfolio/refresh-prices', { method: 'POST' });
      const remoteById = new Map(remoteState.portfolios.map((portfolio) => [portfolio.id, portfolio]));
      setPortfolios((local) => local.map((portfolio) => {
        const remote = remoteById.get(portfolio.id);
        if (!remote) return portfolio;
        const quotesByTicker = new Map(remote.stocks.map((stock) => [stock.ticker.toUpperCase(), stock]));
        return {
          ...portfolio,
          stocks: portfolio.stocks.map((stock) => {
            const updated = quotesByTicker.get(stock.ticker.toUpperCase());
            if (!updated) return stock;
            return {
              ...stock,
              currentPrice: updated.currentPrice,
              weight: updated.weight,
              quantity: updated.quantity,
              priceTime: updated.priceTime,
              quoteError: updated.quoteError,
              currency: updated.currency,
              sourceCurrency: updated.sourceCurrency,
              fxRate: updated.fxRate,
            };
          }),
        };
      }));
      setPortfolioSyncError('');
      showMessage('시세 갱신 완료', '서버 시세와 보유 종목의 평가금액 및 수익률을 갱신했습니다.');
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      setPortfolioSyncError(message);
      showMessage('시세 갱신 실패', message);
    } finally {
      setIsRefreshingPortfolio(false);
    }
  };

  // 포트폴리오 정량 분석 리포트
  const portfolioAnalysis = useMemo(() => {
    if (!currentPortfolio || currentPortfolio.stocks.length === 0) {
      return {
        techWeight: 0,
        recentOneYearMdd: '계산 준비 중',
        cashWeight: 0,
        diversityScore: 0,
        aiSummary: ['등록된 종목이 없습니다.'],
      };
    }

    const techSum = currentPortfolio.stocks
      .filter((p) => p.sector.includes('IT') || p.sector.includes('기술') || p.sector.includes('레버리지') || p.sector.includes('반도체'))
      .reduce((sum, item) => sum + item.weight, 0);

    const cashItem = currentPortfolio.stocks.find((p) => p.ticker === 'CASH' || p.sector.includes('현금'));
    const cashWeight = cashItem ? cashItem.weight : 0;

    const summary: string[] = [];
    if (techSum >= 60) {
      summary.push(`기술·성장 섹터 비중이 ${techSum.toFixed(0)}%로 집중되어 있어 시장 지수 변동에 민감하게 반응하는 구조입니다.`);
    } else {
      summary.push(`특정 기술 섹터 쏠림이 ${techSum.toFixed(0)}% 수준으로 완화되어 있어 상대적으로 고른 섹터 분포를 보입니다.`);
    }

    if (cashWeight < 15) {
      summary.push(`현금성 자산 비중이 ${cashWeight.toFixed(0)}%로 낮아, 급격한 지수 조정 발생 시 추가 분할 진입 여력이 제한될 수 있습니다.`);
    } else {
      summary.push(`현금성 자산 비중이 ${cashWeight.toFixed(0)}%로 확보되어 있어, 시장 급변 시 분할 매수 룰을 집행할 유동성 버퍼를 보유하고 있습니다.`);
    }

    summary.push('현재 손익은 등록한 매입 단가와 서버에서 갱신한 현재가를 비교합니다. 포트폴리오 단위의 실제 과거 MDD 분석은 아직 제공하지 않습니다.');

    return {
      techWeight: techSum,
      recentOneYearMdd: '계산 준비 중',
      cashWeight,
      aiSummary: summary,
    };
  }, [currentPortfolio]);

  const weightedPortfolioReturn = useMemo(() => {
    if (!currentPortfolio?.stocks.length) return null;
    const investedWeight = currentPortfolio.stocks
      .filter((stock) => stock.ticker !== 'CASH' && stock.buyPrice > 0)
      .reduce((sum, stock) => sum + stock.weight, 0);
    if (investedWeight <= 0) return null;
    const weightedReturn = currentPortfolio.stocks
      .filter((stock) => stock.ticker !== 'CASH' && stock.buyPrice > 0)
      .reduce((sum, stock) => sum + ((stock.currentPrice - stock.buyPrice) / stock.buyPrice) * stock.weight, 0);
    return weightedReturn / investedWeight * 100;
  }, [currentPortfolio]);

  // ==========================================
  // 8. 룰 빌더 & 백테스트 연산
  // ==========================================
  const applyRulePreset = (presetType: 'defensive' | 'balanced' | 'aggressive') => {
    invalidateBacktest();
    setCurrentPreset(presetType);
    if (presetType === 'defensive') {
      setRules({ timing: 20, splitCount: 5, takeProfit: 8, stopLoss: 4, safetyMode: 0 });
    } else if (presetType === 'balanced') {
      setRules({ timing: 35, splitCount: 3, takeProfit: 15, stopLoss: 6, safetyMode: 30 });
    } else if (presetType === 'aggressive') {
      setRules({ timing: 80, splitCount: 2, takeProfit: 25, stopLoss: 10, safetyMode: 80 });
    }
  };

  const handleSliderChange = (key: keyof PracticalRuleParams, val: number) => {
    invalidateBacktest();
    setCurrentPreset('custom');
    setRules((prev) => ({ ...prev, [key]: val }));
  };

  const handleToggleStock = (ticker: string) => {
    invalidateBacktest();
    if (selectedStocks.includes(ticker)) {
      if (selectedStocks.length > 1) {
        setSelectedStocks(selectedStocks.filter((s) => s !== ticker));
      }
    } else {
      setSelectedStocks([...selectedStocks, ticker]);
    }
  };

  const handleSelectAllStocks = () => {
    invalidateBacktest();
    setSelectedStocks(tradeableStockList.map((s) => s.ticker));
  };

  const handleResetStocks = () => {
    invalidateBacktest();
    if (tradeableStockList.length > 0) {
      setSelectedStocks([tradeableStockList[0].ticker]);
    } else {
      setSelectedStocks([]);
    }
  };

  const customDaysDiff = useMemo(() => {
    try {
      const start = new Date(startDate).getTime();
      const end = new Date(endDate).getTime();
      const diff = Math.round((end - start) / (1000 * 60 * 60 * 24));
      return isNaN(diff) || diff < 1 ? 1 : diff;
    } catch {
      return 30;
    }
  }, [startDate, endDate]);

  const resolveBacktestDates = () => {
    if (dateMode === 'custom') return { startDate, endDate };
    const today = new Date();
    const toIsoDate = (value: Date) => `${value.getFullYear()}-${String(value.getMonth() + 1).padStart(2, '0')}-${String(value.getDate()).padStart(2, '0')}`;
    const rangeEnd = new Date(today.getFullYear(), today.getMonth(), today.getDate());
    const rangeStart = new Date(rangeEnd);
    if (customRange === 'ALL') rangeStart.setFullYear(rangeStart.getFullYear() - 10);
    else rangeStart.setMonth(rangeStart.getMonth() - ({ '3M': 3, '6M': 6, '1Y': 12, '3Y': 36 }[customRange]));
    return { startDate: toIsoDate(rangeStart), endDate: toIsoDate(rangeEnd) };
  };

  const handleRunBacktest = async () => {
    const targets = selectedStocks
      .filter((ticker) => ticker !== 'CASH')
      .map((ticker) => {
        const stock = tradeableStockList.find((item) => item.ticker === ticker);
        return { ticker, name: stock?.name ?? ticker };
      });
    if (targets.length === 0) {
      setBacktestError('백테스트할 종목을 1개 이상 선택해주세요.');
      return;
    }
    const dates = resolveBacktestDates();
    const requestId = backtestRequestId.current + 1;
    backtestRequestId.current = requestId;
    setBacktestLoading(true);
    setBacktestError('');
    try {
      const result = await sandboxRequest<BacktestResult>('/backtest', {
        method: 'POST',
        body: JSON.stringify({ targets, parameters: rules, ...dates }),
      });
      if (backtestRequestId.current === requestId) setBacktestResult(result);
    } catch (error) {
      if (backtestRequestId.current === requestId) setBacktestError(error instanceof Error ? error.message : String(error));
    } finally {
      if (backtestRequestId.current === requestId) setBacktestLoading(false);
    }
  };

  const handleRequestBrowserNotifications = async () => {
    if (Platform.OS !== 'web' || typeof window === 'undefined' || !('Notification' in window)) {
      showMessage('기기 알림', '현재 Android 앱은 앱을 열어 둔 동안 시그널을 확인할 수 있습니다. 앱이 닫혀 있을 때 받는 푸시 알림은 아직 연결되지 않았습니다.');
      return;
    }
    const permission = await window.Notification.requestPermission();
    setBrowserNotificationPermission(permission);
    if (permission === 'granted') {
      new window.Notification('샌드박스 알림 설정 완료', { body: '룰 조건이 충족되면 이 브라우저로 알려드립니다.' });
    }
  };

  const handleTestSandboxNotification = async () => {
    if (Platform.OS === 'web' && typeof window !== 'undefined' && 'Notification' in window) {
      if (window.Notification.permission !== 'granted') {
        alert('먼저 브라우저 알림을 허용해주세요.');
        return;
      }
    }
    try {
      const event = await sandboxRequest<SandboxEvent>('/test-notification', { method: 'POST' });
      notifiedSandboxEventIds.current.add(event.id);
      setSandboxEvents((previous) => [event, ...previous.filter((item) => item.id !== event.id)].slice(0, 30));
      notifySandboxEvent(event);
      const logs = await sandboxRequest<SandboxAuditLog[]>('/audit?limit=50');
      setSandboxAuditLogs(logs);
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      if (Platform.OS === 'web') alert(`테스트 알림 전송 실패: ${message}`);
      else Alert.alert('테스트 알림 전송 실패', message);
    }
  };

  const handleDeployRule = async () => {
    if (selectedStocks.length === 0) {
      alert('감시할 대상 종목을 최소 1개 이상 선택해주세요.');
      return;
    }

    const targetNames = selectedStocks.map((ticker) => {
      const found = tradeableStockList.find((s) => s.ticker === ticker);
      return found ? found.name : ticker;
    });

    const formattedName = `${targetNames.join(', ')} 샌드박스`;
    const targetDetails = selectedStocks.map((ticker) => {
      const stock = tradeableStockList.find((item) => item.ticker === ticker);
      return {
        ticker,
        name: stock?.name || ticker,
        referencePrice: stock?.buyPrice || stock?.currentPrice || 0,
      };
    });

    try {
      const created = await sandboxRequest<SandboxRuleResponse>('/rules', {
        method: 'POST',
        body: JSON.stringify({
          id: `rule-${Date.now()}`,
          name: formattedName,
          targets: targetDetails,
          parameters: rules,
          forwardReturn: backtestResult?.totalReturn ?? 0,
          mdd: backtestResult?.mdd ?? 0,
          winRate: backtestResult?.winRate ?? 0,
        }),
      });
      setDeployedRules((previous) => [fromSandboxApi(created), ...previous]);
      setActiveTab('sandbox');
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error);
      alert(`샌드박스 룰을 서버에 등록하지 못했습니다.\n${message}`);
    }
  };

  const handleDeleteRule = async (id: string, name: string) => {
    confirmAction('샌드박스 룰 삭제', `[${name}]을(를) 샌드박스에서 정말 삭제하시겠습니까?`, async () => {
      try {
        await sandboxRequest(`/rules/${encodeURIComponent(id)}`, { method: 'DELETE' });
        setDeployedRules((previous) => previous.filter((rule) => rule.id !== id));
      } catch (error) {
        alert(`룰 삭제에 실패했습니다. ${error instanceof Error ? error.message : String(error)}`);
      }
    });
  };

  // ==========================================
  // 9. 랭킹 리더보드 & 소셜 핸들러
  // ==========================================
  const handlePublishToLeaderboard = () => {
    if (deployedRules.length === 0) {
      alert('등록할 샌드박스가 없습니다. 먼저 룰을 생성해주세요.');
      return;
    }
    const targetSandbox = deployedRules.find((r) => r.id === selectedSandboxToShare) || deployedRules[0];

    const newItem: LeaderboardItem = {
      id: `lead-${Date.now()}`,
      author: '나의 샌드박스 (본인)',
      title: shareComment.trim() || targetSandbox.name,
      targetTicker: targetSandbox.targets ? targetSandbox.targets.join(', ') : '포트폴리오',
      summaryTag: targetSandbox.sliderSummary,
      forwardReturn: targetSandbox.forwardReturn || 14.5,
      mdd: targetSandbox.mdd || 6.2,
      winRate: targetSandbox.winRate || 76,
      trackedDays: 1,
      forks: 0,
      likes: 1,
      isLiked: true,
    };

    setLeaderboard([newItem, ...leaderboard]);
    setShareComment('');
    alert(`[${targetSandbox.name}]이 랭킹 리더보드에 성공적으로 등록되었습니다!`);
  };

  const handleToggleLike = (id: string) => {
    setLeaderboard((prev) =>
      prev.map((item) => {
        if (item.id === id) {
          const currentlyLiked = item.isLiked;
          return {
            ...item,
            likes: currentlyLiked ? item.likes - 1 : item.likes + 1,
            isLiked: !currentlyLiked,
          };
        }
        return item;
      })
    );
  };

  const handleFork = (item: LeaderboardItem) => {
    const rawTicker = item.targetTicker.split(',')[0].trim();
    if (tradeableStockList.some((s) => s.ticker === rawTicker)) {
      setSelectedStocks([rawTicker]);
    }
    setActiveTab('builder');
  };

  const sortedLeaderboard = useMemo(() => {
    const list = [...leaderboard];
    if (rankSortBy === 'return') {
      return list.sort((a, b) => b.forwardReturn - a.forwardReturn);
    } else if (rankSortBy === 'balanced') {
      return list.sort((a, b) => (b.forwardReturn / Math.max(0.1, b.mdd)) - (a.forwardReturn / Math.max(0.1, a.mdd)));
    } else if (rankSortBy === 'likes') {
      return list.sort((a, b) => b.likes - a.likes);
    }
    return list;
  }, [leaderboard, rankSortBy]);

  if (!isHydrated || !authReady) {
    return (
      <View style={[styles.safeArea, { justifyContent: 'center', alignItems: 'center' }]}>
        <ActivityIndicator size="large" color="#2563eb" />
        <Text style={{ marginTop: 12, color: '#64748b', fontSize: 13, fontWeight: '600' }}>
          저장된 핀테크 샌드박스를 불러오는 중...
        </Text>
      </View>
    );
  }

  if (authRequired && !isAuthenticated) {
    return (
      <SafeAreaView style={styles.safeArea}>
        <View style={styles.loginScreen}>
          <View style={styles.loginCard}>
            <View style={styles.loginBrandMark}><Text style={styles.loginBrandMarkText}>F</Text></View>
            <Text style={styles.loginEyebrow}>PRIVATE BETA</Text>
            <Text style={styles.loginTitle}>개인 샌드박스에 로그인</Text>
            <Text style={styles.loginDescription}>서비스 소유자에게 받은 접속 비밀번호를 입력하세요.</Text>
            <TextInput
              value={loginPassword}
              onChangeText={setLoginPassword}
              placeholder="접속 비밀번호"
              placeholderTextColor="#91a0b3"
              secureTextEntry
              autoCapitalize="none"
              autoCorrect={false}
              onSubmitEditing={handlePrivateLogin}
              returnKeyType="go"
              style={styles.loginInput}
              accessibilityLabel="접속 비밀번호"
            />
            {loginError ? <Text style={styles.loginError}>{loginError}</Text> : null}
            <TouchableOpacity style={[styles.loginButton, isLoggingIn && styles.loginButtonDisabled]} onPress={handlePrivateLogin} disabled={isLoggingIn}>
              <Text style={styles.loginButtonText}>{isLoggingIn ? '확인 중…' : '안전하게 로그인'}</Text>
            </TouchableOpacity>
            <Text style={styles.loginFootnote}>로그인 세션은 이 기기에 저장되며 30일 후 만료됩니다.</Text>
          </View>
        </View>
      </SafeAreaView>
    );
  }

  return (
    <SafeAreaView style={styles.safeArea}>
      <Modal
        visible={showPortfolioNameDialog}
        transparent
        animationType="fade"
        onRequestClose={() => setShowPortfolioNameDialog(false)}
      >
        <View style={styles.dialogOverlay}>
          <View style={styles.dialogCard}>
            <Text style={styles.dialogTitle}>새 포트폴리오 이름</Text>
            <TextInput
              value={portfolioNameDraft}
              onChangeText={setPortfolioNameDraft}
              placeholder="포트폴리오 이름"
              style={styles.platformInput}
              autoFocus
              returnKeyType="done"
              onSubmitEditing={() => {
                createPortfolioNamed(portfolioNameDraft);
                setShowPortfolioNameDialog(false);
              }}
            />
            <View style={styles.dialogActions}>
              <TouchableOpacity style={styles.cancelBtn} onPress={() => setShowPortfolioNameDialog(false)}>
                <Text style={styles.cancelBtnText}>취소</Text>
              </TouchableOpacity>
              <TouchableOpacity
                style={styles.saveBtn}
                onPress={() => {
                  createPortfolioNamed(portfolioNameDraft);
                  setShowPortfolioNameDialog(false);
                }}
              >
                <Text style={styles.saveBtnText}>만들기</Text>
              </TouchableOpacity>
            </View>
          </View>
        </View>
      </Modal>
      <View style={styles.container}>
        {/* 상단 글로벌 헤더 */}
        <View style={styles.header}>
          <View style={styles.brandMark}><Text style={styles.brandMarkText}>F</Text></View>
          <View style={styles.headerCopy}>
            <Text style={styles.headerEyebrow}>FINTECH SANDBOX</Text>
            <Text style={styles.headerSub}>포트폴리오 전략을 설계하고 검증하세요</Text>
          </View>
          {authRequired ? (
            <TouchableOpacity style={styles.logoutButton} onPress={handlePrivateLogout}>
              <Text style={styles.logoutButtonText}>로그아웃</Text>
            </TouchableOpacity>
          ) : (
            <View style={styles.headerStatus}><View style={styles.headerStatusDot} /><Text style={styles.headerStatusText}>샌드박스</Text></View>
          )}
        </View>

        {/* 탭 내비게이션 바 */}
        <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.tabBar} contentContainerStyle={styles.tabBarContent}>
          <TouchableOpacity
            style={[styles.tabItem, activeTab === 'onboard' && styles.tabItemActive]}
            onPress={() => setActiveTab('onboard')}
          >
            <Text style={[styles.tabText, activeTab === 'onboard' && styles.tabTextActive]}>포트폴리오</Text>
          </TouchableOpacity>
          <TouchableOpacity
            style={[styles.tabItem, activeTab === 'builder' && styles.tabItemActive]}
            onPress={() => setActiveTab('builder')}
          >
            <Text style={[styles.tabText, activeTab === 'builder' && styles.tabTextActive]}>룰 빌더</Text>
          </TouchableOpacity>
          <TouchableOpacity
            style={[styles.tabItem, activeTab === 'sandbox' && styles.tabItemActive]}
            onPress={() => setActiveTab('sandbox')}
          >
            <Text style={[styles.tabText, activeTab === 'sandbox' && styles.tabTextActive]}>
              샌드박스 <Text style={[styles.tabCount, activeTab === 'sandbox' && styles.tabCountActive]}>{deployedRules.length}</Text>
            </Text>
          </TouchableOpacity>
          <TouchableOpacity
            style={[styles.tabItem, activeTab === 'social' && styles.tabItemActive]}
            onPress={() => setActiveTab('social')}
          >
            <Text style={[styles.tabText, activeTab === 'social' && styles.tabTextActive]}>전략 랭킹</Text>
          </TouchableOpacity>
        </ScrollView>

        {portfolioSyncError ? (
          <View style={styles.syncWarning}>
            <Text style={styles.syncWarningTitle}>클라우드 저장 대기 중</Text>
            <Text style={styles.syncWarningText}>현재 기기 데이터는 유지됩니다. 서버 연결이 복구되면 다시 동기화됩니다.</Text>
          </View>
        ) : null}

        {/* 본문 스크롤 영역 */}
        <ScrollView contentContainerStyle={styles.content}>
          {/* TAB 1: 포트폴리오 캡처 & 다중 포트폴리오 관리 */}
          {activeTab === 'onboard' && (
            <View>
              <View style={styles.overviewCard}>
                <View style={styles.overviewTopline}>
                  <View><Text style={styles.overviewEyebrow}>PORTFOLIO OVERVIEW</Text><Text style={styles.overviewTitle}>{currentPortfolio.name}</Text></View>
                  <View style={styles.overviewIcon}><Text style={styles.overviewIconText}>↗</Text></View>
                </View>
                <Text style={styles.overviewMetricLabel}>보유 종목 가중 평균 수익률</Text>
                <Text style={[styles.overviewMetric, weightedPortfolioReturn !== null && weightedPortfolioReturn < 0 && styles.overviewMetricNegative]}>
                  {weightedPortfolioReturn === null ? '—' : `${weightedPortfolioReturn > 0 ? '+' : ''}${weightedPortfolioReturn.toFixed(2)}%`}
                </Text>
                <Text style={styles.overviewFootnote}>입력된 비중과 평단가를 기준으로 계산한 참고 지표입니다.</Text>
                <View style={styles.overviewDivider} />
                <View style={styles.overviewStats}>
                  <View><Text style={styles.overviewStatLabel}>보유 자산</Text><Text style={styles.overviewStatValue}>{currentPortfolio.stocks.length}<Text style={styles.overviewStatUnit}> 종목</Text></Text></View>
                  <View style={styles.overviewStatRule} />
                  <View><Text style={styles.overviewStatLabel}>기술·성장 비중</Text><Text style={styles.overviewStatValue}>{portfolioAnalysis.techWeight.toFixed(0)}<Text style={styles.overviewStatUnit}>%</Text></Text></View>
                  <View style={styles.overviewStatRule} />
                  <View><Text style={styles.overviewStatLabel}>현금 비중</Text><Text style={styles.overviewStatValue}>{portfolioAnalysis.cashWeight.toFixed(0)}<Text style={styles.overviewStatUnit}>%</Text></Text></View>
                </View>
              </View>
              {/* 다중 포트폴리오 목록 바 */}
              <View style={styles.card}>
                <View style={styles.portfolioNavHeader}>
                  <Text style={styles.cardTitle}>📂 내 포트폴리오 목록</Text>
                  <TouchableOpacity style={styles.createPortBtn} onPress={handleCreatePortfolio}>
                    <Text style={styles.createPortBtnText}>+ 새 포트폴리오</Text>
                  </TouchableOpacity>
                </View>
                <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.portfolioScroll}>
                  {portfolios.map((p) => {
                    const isSelected = p.id === selectedPortfolioId;
                    return (
                      <View key={p.id} style={[styles.portfolioChip, isSelected && styles.portfolioChipActive]}>
                        <TouchableOpacity onPress={() => setSelectedPortfolioId(p.id)}>
                          <Text style={[styles.portfolioChipText, isSelected && styles.portfolioChipTextActive]}>
                            {p.name} ({p.stocks.length})
                          </Text>
                        </TouchableOpacity>
                        {portfolios.length > 1 && (
                          <TouchableOpacity
                            style={styles.delPortIcon}
                            onPress={() => handleDeletePortfolio(p.id, p.name)}
                          >
                            <Text style={styles.delPortIconText}>×</Text>
                          </TouchableOpacity>
                        )}
                      </View>
                    );
                  })}
                </ScrollView>
              </View>

              {/* 포트폴리오 캡처 등록 카드 */}
              <View style={styles.card}>
                <View style={styles.stockHeaderRow}>
                  <Text style={styles.cardTitle}>[{currentPortfolio.name}] 캡처 등록</Text>
                  <Text style={styles.stockCountBadge}>{currentPortfolio.captureCount}회 등록됨</Text>
                </View>
                <Text style={styles.cardDesc}>
                  증권사 계좌 스크린샷을 등록하면 Vision AI가 보유 자산을 자동 추출합니다. 이미 존재하는 종목은 비중과 평단가를 최신 값으로 동기화합니다.
                </Text>

                {isOcrProcessing ? (
                  <View style={styles.ocrLoadingBox}>
                    <ActivityIndicator size="small" color="#2563eb" />
                    <Text style={styles.ocrLoadingText}>Vision AI 엔진이 스크린샷 내 자산 목록을 인식하고 있습니다...</Text>
                  </View>
                ) : !currentPortfolio.isUploaded && currentPortfolio.stocks.length === 0 ? (
                  <TouchableOpacity style={styles.uploadBox} onPress={() => handlePickAndAnalyzeImage(false)}>
                    <Text style={styles.uploadIcon}>📷</Text>
                    <Text style={styles.uploadPrompt}>포트폴리오 캡처 스크린샷 선택 및 인식</Text>
                    <Text style={styles.uploadSub}>토스증권, 키움, 한투 등 증권사 화면 이미지 자동 추출</Text>
                  </TouchableOpacity>
                ) : (
                  <View style={styles.uploadSuccessBox}>
                    <View style={{ flexDirection: 'row', justifyContent: 'space-between', alignItems: 'center' }}>
                      <Text style={styles.uploadSuccessBadge}>✓ 인식 및 동기화 완료</Text>
                      <TouchableOpacity
                        style={styles.reUploadBtn}
                        onPress={() => handlePickAndAnalyzeImage(true)}
                      >
                        <Text style={styles.reUploadBtnText}>+ 다른 캡처 추가/동기화</Text>
                      </TouchableOpacity>
                    </View>
                    <Text style={styles.uploadSuccessText}>
                      스크린샷 데이터를 기반으로 중복 검사 및 갱신이 완료되었습니다.
                    </Text>
                  </View>
                )}
              </View>

              {/* 보유 자산 목록 & 수동 에디터 */}
              <View style={styles.card}>
                <View style={styles.stockHeaderRow}>
                  <Text style={styles.cardTitle}>보유 자산 내역 ({currentPortfolio.stocks.length}종목)</Text>
                  <View style={styles.stockHeaderActions}>
                    <TouchableOpacity style={styles.manualAddBtn} onPress={handleRefreshPortfolioPrices} disabled={isRefreshingPortfolio}>
                      <Text style={styles.manualAddBtnText}>{isRefreshingPortfolio ? '갱신 중…' : '↻ 시세 갱신'}</Text>
                    </TouchableOpacity>
                    <TouchableOpacity style={styles.manualAddBtn} onPress={handleStartAdd}>
                      <Text style={styles.manualAddBtnText}>+ 종목 추가</Text>
                    </TouchableOpacity>
                  </View>
                </View>
                <Text style={styles.cardDesc}>
                  각 종목이 전체 자산에서 차지하는 포트폴리오 내 비중과 수익률을 실시간으로 확인하고 관리할 수 있습니다.
                </Text>

                {(editingId || isAddingNew) && (
                  <View style={styles.editorBox}>
                    <Text style={styles.editorTitle}>
                      {isAddingNew ? '📝 신규 자산 직접 등록' : '✏️ 자산 데이터 수정'}
                    </Text>
                    <View style={styles.inputGrid}>
                      <View style={styles.inputCol}>
                        <Text style={styles.inputLabel}>종목명</Text>
                        <PlatformInput
                          inputType="text"
                          value={formName}
                          onValueChange={setFormName}
                          placeholder="예: 삼성전자"
                        />
                      </View>
                      <View style={styles.inputCol}>
                        <Text style={styles.inputLabel}>티커/코드</Text>
                        <PlatformInput
                          inputType="text"
                          value={formTicker}
                          onValueChange={setFormTicker}
                          placeholder="예: 005930.KS"
                        />
                      </View>
                    </View>
                    <View style={[styles.inputGrid, { marginTop: 8 }]}>
                      <View style={styles.inputCol}>
                        <Text style={styles.inputLabel}>자산 내 비중 (%)</Text>
                        <PlatformInput
                          inputType="number"
                          value={formWeight}
                          onValueChange={setFormWeight}
                          placeholder="예: 25"
                        />
                      </View>
                      <View style={styles.inputCol}>
                        <Text style={styles.inputLabel}>평균 매입단가 (원)</Text>
                        <PlatformInput
                          inputType="number"
                          value={formBuyPrice}
                          onValueChange={setFormBuyPrice}
                          placeholder={isAddingNew ? '비우면 등록 시세를 기준가로 사용' : '예: 72000'}
                        />
                      </View>
                      <View style={styles.inputCol}>
                        <Text style={styles.inputLabel}>보유 수량</Text>
                        <PlatformInput
                          inputType="number"
                          value={formQuantity}
                          onValueChange={setFormQuantity}
                          placeholder="예: 11"
                        />
                      </View>
                    </View>
                    <Text style={styles.quoteHintText}>현재가는 서버 시세를 원화로 조회합니다. 매입 단가와 보유 수량을 입력하면 평가액·수익률을 계산합니다.</Text>
                    <View style={styles.editorBtnRow}>
                      <TouchableOpacity
                        style={styles.cancelBtn}
                        onPress={() => {
                          setEditingId(null);
                          setIsAddingNew(false);
                        }}
                      >
                        <Text style={styles.cancelBtnText}>취소</Text>
                      </TouchableOpacity>
                      <TouchableOpacity style={[styles.saveBtn, isSavingStock && styles.disabledButton]} onPress={handleSaveForm} disabled={isSavingStock}>
                        {isSavingStock ? <ActivityIndicator color="#fff" /> : <Text style={styles.saveBtnText}>시세 확인 후 저장</Text>}
                      </TouchableOpacity>
                    </View>
                  </View>
                )}

                {currentPortfolio.stocks.length === 0 ? (
                  <Text style={styles.emptyText}>등록된 종목이 없습니다. 캡처를 등록하거나 직접 추가하세요.</Text>
                ) : (
                  currentPortfolio.stocks.map((item) => {
                    const isCash = item.ticker === 'CASH' || item.sector.includes('현금');
                    const returnRate = !isCash && item.buyPrice > 0
                      ? ((item.currentPrice - item.buyPrice) / item.buyPrice) * 100
                      : 0;
                    const isPositive = returnRate > 0;
                    const isNegative = returnRate < 0;

                    return (
                      <View key={item.id} style={styles.tableRowCard}>
                        <View style={styles.stockItemTopRow}>
                          <View style={{ flex: 1, marginRight: 8 }}>
                            <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
                              <Text style={styles.stockName}>{item.name}</Text>
                              <Text style={styles.stockTickerBadge}>{item.ticker}</Text>
                            </View>
                            <Text style={styles.stockSectorText}>{item.sector}</Text>
                          </View>

                          <View style={styles.stockPriceCol}>
                            {!isCash ? (
                              <View style={[
                                styles.returnBadge,
                                isPositive ? styles.returnBadgePos : isNegative ? styles.returnBadgeNeg : styles.returnBadgeZero,
                              ]}>
                                <Text style={[
                                  styles.returnBadgeText,
                                  isPositive ? styles.returnTextPos : isNegative ? styles.returnTextNeg : styles.returnTextZero,
                                ]}>
                                  수익률 {isPositive ? `+${returnRate.toFixed(2)}%` : `${returnRate.toFixed(2)}%`}
                                </Text>
                              </View>
                            ) : (
                              <View style={styles.returnBadgeZero}>
                                <Text style={styles.returnTextZero}>수익률 0.00%</Text>
                              </View>
                            )}
                            <Text style={styles.stockSubPriceText}>
                              현재 {item.currentPrice.toLocaleString()}원 · 평단 {item.buyPrice.toLocaleString()}원
                              {item.quantity != null ? ` · ${item.quantity.toLocaleString()}주` : ''}
                            </Text>
                            {item.quantity != null ? (
                              <Text style={styles.quoteHintText}>평가액 {(item.currentPrice * item.quantity).toLocaleString()}원{item.sourceCurrency && item.sourceCurrency !== 'KRW' ? ` · ${item.sourceCurrency} 환산` : ''}</Text>
                            ) : null}
                            {item.quoteError ? (
                              <Text style={styles.quoteErrorText}>시세 갱신 실패 · 마지막 가격 유지</Text>
                            ) : item.priceTime ? (
                              <Text style={styles.quoteHintText}>시세 기준 {new Date(item.priceTime).toLocaleString()}</Text>
                            ) : null}
                          </View>
                        </View>

                        <View style={styles.stockItemBottomRow}>
                          <View style={styles.weightVisualContainer}>
                            <View style={styles.weightLabelRow}>
                              <Text style={styles.weightLabelTitle}>자산 내 비중</Text>
                              <Text style={styles.weightLabelValue}>{item.weight}%</Text>
                            </View>
                            <View style={styles.weightTrack}>
                              <View
                                style={[
                                  styles.weightFill,
                                  { width: `${Math.min(100, Math.max(0, item.weight))}%` },
                                ]}
                              />
                            </View>
                          </View>

                          <View style={styles.itemActionGroup}>
                            <TouchableOpacity
                              style={styles.editItemBtn}
                              onPress={() => handleStartEdit(item)}
                            >
                              <Text style={styles.editItemBtnText}>수정</Text>
                            </TouchableOpacity>
                            <TouchableOpacity
                              style={styles.delItemBtn}
                              onPress={() => handleDeleteStockItem(item.id, item.name)}
                            >
                              <Text style={styles.delItemBtnText}>삭제</Text>
                            </TouchableOpacity>
                          </View>
                        </View>
                      </View>
                    );
                  })
                )}
              </View>

              {/* 포트폴리오 정량 분석 */}
              {currentPortfolio.stocks.length > 0 && (
                <View style={styles.card}>
                  <View style={styles.analysisHeaderRow}>
                    <Text style={styles.cardTitle}>포트폴리오 정량 분석</Text>
                    <View style={styles.aiBadge}>
                      <Text style={styles.aiBadgeText}>구성 분석 요약</Text>
                    </View>
                  </View>
                  <Text style={styles.cardDesc}>
                    등록된 종목 비중을 기준으로 포트폴리오 구성을 요약합니다. 과거 시장 통계 기반 위험 지표는 아직 제공하지 않습니다.
                  </Text>

                  <View style={styles.analysisGrid}>
                    <View style={styles.analysisItem}>
                      <Text style={styles.analysisItemLabel}>주요 섹터 집중도 (IT/기술)</Text>
                      <Text style={styles.analysisItemValue}>{portfolioAnalysis.techWeight.toFixed(1)}%</Text>
                      <Text style={styles.analysisItemSub}>기술 및 반도체 섹터 비중</Text>
                    </View>
                    <View style={styles.analysisItem}>
                      <Text style={styles.analysisItemLabel}>포트폴리오 과거 MDD</Text>
                      <Text style={styles.analysisItemValue}>{portfolioAnalysis.recentOneYearMdd}</Text>
                      <Text style={styles.analysisItemSub}>실제 과거 데이터 분석 미구현</Text>
                    </View>
                    <View style={styles.analysisItem}>
                      <Text style={styles.analysisItemLabel}>현금성 자산 비중</Text>
                      <Text style={styles.analysisItemValue}>{portfolioAnalysis.cashWeight.toFixed(1)}%</Text>
                      <Text style={styles.analysisItemSub}>추가 분할 매수 버퍼</Text>
                    </View>
                  </View>

                  <View style={styles.aiFeedbackContainer}>
                    <Text style={styles.aiFeedbackTitle}>💡 AI 구조 분석 요약 리포트</Text>
                    {portfolioAnalysis.aiSummary.map((text, idx) => (
                      <View key={idx} style={styles.feedbackBulletRow}>
                        <Text style={styles.feedbackBullet}>•</Text>
                        <Text style={styles.feedbackBulletText}>{text}</Text>
                      </View>
                    ))}
                  </View>

                  <View style={styles.legalDisclaimerBox}>
                    <Text style={styles.legalDisclaimerText}>
                      ※ 본 분석 리포트는 특정 종목의 매수·매도를 추천하는 투자자문이 아니며, 사용자가 등록한 자산 배분 비중의 정량적 통계 수치만을 요약하여 제공합니다.
                    </Text>
                  </View>

                  <TouchableOpacity
                    style={styles.primaryBtn}
                    onPress={() => {
                      setBuilderPortfolioId(selectedPortfolioId);
                      setActiveTab('builder');
                    }}
                  >
                    <Text style={styles.primaryBtnText}>이 포트폴리오 기반으로 룰 세팅하기 →</Text>
                  </TouchableOpacity>
                </View>
              )}
            </View>
          )}

          {/* TAB 2: 룰 빌더 & 시뮬레이션 인터랙티브 차트 */}
          {activeTab === 'builder' && (
            <View>
              {/* 내 포트폴리오 선택 카드 */}
              <View style={styles.card}>
                <View style={styles.stockHeaderRow}>
                  <Text style={styles.cardTitle}>📂 연동할 포트폴리오 선택</Text>
                  <Text style={styles.stockCountBadge}>{portfolios.length}개 보유</Text>
                </View>
                <Text style={styles.cardDesc}>
                  선택한 포트폴리오의 실제 보유 종목이 아래 타깃 종목 리스트에 실시간 연동됩니다.
                </Text>

                <ScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.builderPortScroll}>
                  {portfolios.map((p) => {
                    const isSelected = p.id === builderPortfolioId;
                    const stockNum = p.stocks.filter((s) => s.ticker.toUpperCase() !== 'CASH' && !s.sector.includes('현금')).length;
                    return (
                      <TouchableOpacity
                        key={p.id}
                        style={[styles.builderPortChip, isSelected && styles.builderPortChipActive]}
                        onPress={() => setBuilderPortfolioId(p.id)}
                      >
                        <Text style={[styles.builderPortChipText, isSelected && styles.builderPortChipTextActive]}>
                          {p.name} ({stockNum}종목)
                        </Text>
                      </TouchableOpacity>
                    );
                  })}
                </ScrollView>
              </View>

              {/* 종목 복수 선택 카드 (엄격히 연동된 실제 종목만 표시) */}
              <View style={styles.card}>
                <View style={styles.stockHeaderRow}>
                  <View style={{ flex: 1 }}>
                    <Text style={styles.cardTitle}>타깃 종목 선택 (복수 선택 가능)</Text>
                    <Text style={styles.linkedPortNoticeText}>
                      연동 기준: [{linkedPortfolio.name}]
                    </Text>
                  </View>
                  {tradeableStockList.length > 0 && (
                    <View style={styles.targetActionGroup}>
                      <TouchableOpacity style={styles.targetQuickBtn} onPress={handleSelectAllStocks}>
                        <Text style={styles.targetQuickBtnText}>전체 선택</Text>
                      </TouchableOpacity>
                      <TouchableOpacity style={styles.targetQuickBtn} onPress={handleResetStocks}>
                        <Text style={styles.targetQuickBtnText}>선택 초기화</Text>
                      </TouchableOpacity>
                      <Text style={styles.stockCountBadge}>{selectedStocks.length}개 선택됨</Text>
                    </View>
                  )}
                </View>
                <Text style={styles.cardDesc}>
                  선택된 종목군에 실전 매매 룰셋이 일괄 적용되어 샌드박스에서 모니터링됩니다.
                </Text>

                {tradeableStockList.length === 0 ? (
                  <View style={styles.noStockWarningBox}>
                    <Text style={styles.noStockWarningText}>
                      선택된 포트폴리오에 매매 가능한 주식 종목이 없습니다.{'\n'}
                      [1. 포트폴리오] 탭에서 증권사 스크린샷을 등록하거나 종목을 직접 추가해주세요.
                    </Text>
                    <TouchableOpacity
                      style={styles.goToOnboardBtn}
                      onPress={() => {
                        setSelectedPortfolioId(builderPortfolioId);
                        setActiveTab('onboard');
                      }}
                    >
                      <Text style={styles.goToOnboardBtnText}>종목 등록하러 가기 →</Text>
                    </TouchableOpacity>
                  </View>
                ) : (
                  <View style={styles.chipRow}>
                    {tradeableStockList.map((item) => {
                      const isSelected = selectedStocks.includes(item.ticker);
                      return (
                        <TouchableOpacity
                          key={item.id}
                          style={[styles.chip, isSelected && styles.chipActive]}
                          onPress={() => handleToggleStock(item.ticker)}
                        >
                          <Text style={[styles.chipText, isSelected && styles.chipTextActive]}>
                            {isSelected ? `✓ ${item.name}` : item.name} ({item.ticker})
                          </Text>
                        </TouchableOpacity>
                      );
                    })}
                  </View>
                )}
              </View>

              {/* 표준 추천 프리셋 1초 세팅 카드 */}
              <View style={styles.card}>
                <View style={styles.stockHeaderRow}>
                  <Text style={styles.cardTitle}>⚡ 표준 추천 프리셋 (1초 자동 세팅)</Text>
                  <Text style={styles.presetStatusBadge}>
                    {currentPreset === 'custom' ? '커스텀 조작 중' : '프리셋 적용됨'}
                  </Text>
                </View>
                <Text style={styles.cardDesc}>
                  어려운 수치 설정 없이 투자 성향에 맞는 표준 모델을 선택하면 5대 슬라이더가 자동 세팅됩니다.
                </Text>

                <View style={styles.presetBtnGrid}>
                  <TouchableOpacity
                    style={[styles.presetChoiceBtn, currentPreset === 'defensive' && styles.presetChoiceBtnActive]}
                    onPress={() => applyRulePreset('defensive')}
                  >
                    <Text style={styles.presetIcon}>🛡️</Text>
                    <Text style={[styles.presetTitle, currentPreset === 'defensive' && styles.presetTitleActive]}>
                      안정 방어형
                    </Text>
                    <Text style={styles.presetSub}>5회 분할 · 칼손절(-4%)</Text>
                  </TouchableOpacity>

                  <TouchableOpacity
                    style={[styles.presetChoiceBtn, currentPreset === 'balanced' && styles.presetChoiceBtnActive]}
                    onPress={() => applyRulePreset('balanced')}
                  >
                    <Text style={styles.presetIcon}>⚖️</Text>
                    <Text style={[styles.presetTitle, currentPreset === 'balanced' && styles.presetTitleActive]}>
                      균형 스윙형 (추천)
                    </Text>
                    <Text style={styles.presetSub}>3회 분할 · 익절+15%</Text>
                  </TouchableOpacity>

                  <TouchableOpacity
                    style={[styles.presetChoiceBtn, currentPreset === 'aggressive' && styles.presetChoiceBtnActive]}
                    onPress={() => applyRulePreset('aggressive')}
                  >
                    <Text style={styles.presetIcon}>🚀</Text>
                    <Text style={[styles.presetTitle, currentPreset === 'aggressive' && styles.presetTitleActive]}>
                      모멘텀 공격형
                    </Text>
                    <Text style={styles.presetSub}>돌파 진입 · 익절+25%</Text>
                  </TouchableOpacity>
                </View>
              </View>

              {/* 5대 실전 매매 슬라이더 본체 */}
              <View style={styles.card}>
                <View style={styles.stockHeaderRow}>
                  <Text style={styles.cardTitle}>🎛 실전 매매 룰 감시 빌더 (5-Sliders)</Text>
                  <Text style={styles.recomBadge}>실전 매매형</Text>
                </View>
                <Text style={styles.cardDesc}>
                  슬라이더를 조정한 뒤 백테스트를 실행하면 선택한 과거 시세로 결과와 그래프를 다시 계산합니다.
                </Text>

                {/* 1. 진입 타이밍 */}
                <View style={styles.fiveParamCard}>
                  <View style={styles.fiveParamHeader}>
                    <Text style={styles.fiveParamTitle}>1. 진입 타이밍 (Timing)</Text>
                    <Text style={styles.fiveParamValueBadge}>
                      {rules.timing <= 45
                        ? `눌림목 (RSI ≤ ${Math.round(25 + (rules.timing / 45) * 10)})`
                        : rules.timing >= 75
                        ? '신고가 추세 돌파'
                        : `완만한 눌림 (RSI ≤ ${Math.round(35 + ((rules.timing - 45) / 30) * 10)})`}
                    </Text>
                  </View>
                  <View style={styles.sliderInputWrapper}>
                    <PlatformSlider
                      minimumValue={0}
                      maximumValue={100}
                      step={5}
                      value={rules.timing}
                      onValueChange={(value) => handleSliderChange('timing', value)}
                    />
                  </View>
                  <View style={styles.labelEndpointsRow}>
                    <Text style={[styles.endpointText, rules.timing <= 40 && styles.endpointTextActive]}>
                      ◀ 깊은 눌림목/바닥 반등
                    </Text>
                    <Text style={[styles.endpointText, rules.timing >= 60 && styles.endpointTextActive]}>
                      신고가/추세 돌파 ▶
                    </Text>
                  </View>
                  <TouchableOpacity style={styles.detailToggleBtn} onPress={() => toggleDetail('timing')}>
                    <Text style={styles.detailToggleBtnText}>
                      {expandedDetails.timing ? '상세보기 접기 ▲' : '배후 퀀트 지표 상세보기 ▼'}
                    </Text>
                  </TouchableOpacity>
                  {expandedDetails.timing && (
                    <View style={styles.detailBox}>
                      <Text style={styles.detailTitle}>⚙️ 배후 정량 알고리즘 매핑</Text>
                      <Text style={styles.detailText}>
                        • <Text style={styles.boldText}>눌림목 진입</Text>: 설정한 RSI 기준 이하이고, 가격이 20일 평균보다 5% 이상 낮은 상태에서 반등할 때{'\n'}
                        • <Text style={styles.boldText}>추세 돌파</Text>: 가격이 52주 최고가의 3% 이내이고 20일 지수 평균이 60일 지수 평균보다 높을 때
                      </Text>
                      <Text style={styles.beginnerExplanation}>쉽게 말해: 최근 평균보다 충분히 내려간 뒤 반등하거나, 1년 최고가 가까이에서 상승 흐름이 이어질 때 진입 조건 알림을 보냅니다.</Text>
                    </View>
                  )}
                </View>

                {/* 2. 분할 매수 횟수 */}
                <View style={styles.fiveParamCard}>
                  <View style={styles.fiveParamHeader}>
                    <Text style={styles.fiveParamTitle}>2. 분할 매수 횟수 (Money Mgmt)</Text>
                    <Text style={styles.fiveParamValueBadge}>
                      {rules.splitCount === 1 ? '1회 (전량 진입)' : `${rules.splitCount}회 분할 진입`}
                    </Text>
                  </View>
                  <View style={styles.sliderInputWrapper}>
                    <PlatformSlider
                      minimumValue={1}
                      maximumValue={5}
                      step={1}
                      value={rules.splitCount}
                      onValueChange={(value) => handleSliderChange('splitCount', value)}
                    />
                  </View>
                  <View style={styles.labelEndpointsRow}>
                    <Text style={[styles.endpointText, rules.splitCount === 1 && styles.endpointTextActive]}>
                      ◀ 1회 몰빵 (공격적)
                    </Text>
                    <Text style={[styles.endpointText, rules.splitCount >= 4 && styles.endpointTextActive]}>
                      5회 분할 (안정적 방어) ▶
                    </Text>
                  </View>
                  <TouchableOpacity style={styles.detailToggleBtn} onPress={() => toggleDetail('splitCount')}>
                    <Text style={styles.detailToggleBtnText}>
                      {expandedDetails.splitCount ? '상세보기 접기 ▲' : '배후 퀀트 지표 상세보기 ▼'}
                    </Text>
                  </TouchableOpacity>
                  {expandedDetails.splitCount && (
                    <View style={styles.detailBox}>
                      <Text style={styles.detailTitle}>⚙️ 배후 자금 관리 알고리즘 매핑</Text>
                      <Text style={styles.detailText}>
                        선택한 횟수는 진입 알림에 함께 기록됩니다. 실제 분할 주문이나 자동 매수는 실행하지 않습니다.
                      </Text>
                      <Text style={styles.beginnerExplanation}>쉽게 말해: 진입할 때 자금을 몇 번으로 나눌지 정하는 메모입니다. 앱은 매수 주문을 내지 않고 조건 알림만 보냅니다.</Text>
                    </View>
                  )}
                </View>

                {/* 3. 목표 익절선 */}
                <View style={styles.fiveParamCard}>
                  <View style={styles.fiveParamHeader}>
                    <Text style={styles.fiveParamTitle}>3. 목표 익절선 (Take-Profit)</Text>
                    <Text style={styles.fiveParamValueBadge}>+{rules.takeProfit}%</Text>
                  </View>
                  <View style={styles.sliderInputWrapper}>
                    <PlatformSlider
                      minimumValue={5}
                      maximumValue={30}
                      step={1}
                      value={rules.takeProfit}
                      onValueChange={(value) => handleSliderChange('takeProfit', value)}
                    />
                  </View>
                  <View style={styles.labelEndpointsRow}>
                    <Text style={[styles.endpointText, rules.takeProfit <= 8 && styles.endpointTextActive]}>
                      ◀ 짧은 단기 익절 (+5%)
                    </Text>
                    <Text style={[styles.endpointText, rules.takeProfit >= 20 && styles.endpointTextActive]}>
                      추세 길게 가져가기 (+30%) ▶
                    </Text>
                  </View>
                  <TouchableOpacity style={styles.detailToggleBtn} onPress={() => toggleDetail('takeProfit')}>
                    <Text style={styles.detailToggleBtnText}>
                      {expandedDetails.takeProfit ? '상세보기 접기 ▲' : '배후 퀀트 지표 상세보기 ▼'}
                    </Text>
                  </TouchableOpacity>
                  {expandedDetails.takeProfit && (
                    <View style={styles.detailBox}>
                      <Text style={styles.detailTitle}>⚙️ 배후 청산 알고리즘 매핑</Text>
                      <Text style={styles.detailText}>
                        • <Text style={styles.boldText}>익절 조건</Text>: 평단가보다 +{rules.takeProfit}% 올라가면 익절 조건 알림을 보냅니다. 자동 매도는 하지 않습니다.
                      </Text>
                      <Text style={styles.beginnerExplanation}>쉽게 말해: 내가 산 평균 가격보다 설정한 만큼 오르면 알려줍니다. 매도 여부는 직접 결정합니다.</Text>
                    </View>
                  )}
                </View>

                {/* 4. 손절 및 리스크 방어 */}
                <View style={styles.fiveParamCard}>
                  <View style={styles.fiveParamHeader}>
                    <Text style={styles.fiveParamTitle}>4. 손절 및 리스크 방어 (Risk/Exit)</Text>
                    <Text style={styles.fiveParamValueBadge}>-{rules.stopLoss}%</Text>
                  </View>
                  <View style={styles.sliderInputWrapper}>
                    <PlatformSlider
                      minimumValue={3}
                      maximumValue={15}
                      step={1}
                      value={rules.stopLoss}
                      onValueChange={(value) => handleSliderChange('stopLoss', value)}
                    />
                  </View>
                  <View style={styles.labelEndpointsRow}>
                    <Text style={[styles.endpointText, rules.stopLoss <= 5 && styles.endpointTextActive]}>
                      ◀ 타이트한 칼손절 (-3%)
                    </Text>
                    <Text style={[styles.endpointText, rules.stopLoss >= 10 && styles.endpointTextActive]}>
                      여유 있는 장기호흡 (-15%) ▶
                    </Text>
                  </View>
                  <TouchableOpacity style={styles.detailToggleBtn} onPress={() => toggleDetail('stopLoss')}>
                    <Text style={styles.detailToggleBtnText}>
                      {expandedDetails.stopLoss ? '상세보기 접기 ▲' : '배후 퀀트 지표 상세보기 ▼'}
                    </Text>
                  </TouchableOpacity>
                  {expandedDetails.stopLoss && (
                    <View style={styles.detailBox}>
                      <Text style={styles.detailTitle}>⚙️ 배후 리스크 방어 매핑</Text>
                      <Text style={styles.detailText}>
                        • <Text style={styles.boldText}>손절 조건</Text>: 평단가보다 -{rules.stopLoss}% 내려가면 손절 조건 알림을 보냅니다. 자동 매도는 하지 않습니다.
                      </Text>
                      <Text style={styles.beginnerExplanation}>쉽게 말해: 손실이 설정한 수준에 도달하면 위험을 확인하라고 알려줍니다. 실제 매도 주문은 전송하지 않습니다.</Text>
                    </View>
                  )}
                </View>

                {/* 5. 시장 국면 필터 */}
                <View style={styles.fiveParamCard}>
                  <View style={styles.fiveParamHeader}>
                    <Text style={styles.fiveParamTitle}>5. 시장 국면 필터 (Safety)</Text>
                    <Text style={styles.fiveParamValueBadge}>
                      {rules.safetyMode <= 40 ? '안전 모드 (방어형)' : rules.safetyMode >= 70 ? '적극 모드 (공격형)' : '균형 모드'}
                    </Text>
                  </View>
                  <View style={styles.sliderInputWrapper}>
                    <PlatformSlider
                      minimumValue={0}
                      maximumValue={100}
                      step={5}
                      value={rules.safetyMode}
                      onValueChange={(value) => handleSliderChange('safetyMode', value)}
                    />
                  </View>
                  <View style={styles.labelEndpointsRow}>
                    <Text style={[styles.endpointText, rules.safetyMode <= 40 && styles.endpointTextActive]}>
                      ◀ 지수 폭락장 매매 정지
                    </Text>
                    <Text style={[styles.endpointText, rules.safetyMode >= 60 && styles.endpointTextActive]}>
                      역추세 매매 상시 허용 ▶
                    </Text>
                  </View>
                  <TouchableOpacity style={styles.detailToggleBtn} onPress={() => toggleDetail('safetyMode')}>
                    <Text style={styles.detailToggleBtnText}>
                      {expandedDetails.safetyMode ? '상세보기 접기 ▲' : '배후 시장 매크로 필터 매핑'}
                    </Text>
                  </TouchableOpacity>
                  {expandedDetails.safetyMode && (
                    <View style={styles.detailBox}>
                      <Text style={styles.detailTitle}>⚙️ 배후 시장 매크로 필터 매핑</Text>
                      <Text style={styles.detailText}>
                        • <Text style={styles.boldText}>안전 모드</Text>: 시장 대표 지수가 200일 이동평균선 아래일 경우 개별 종목 매수 알림 자동 일시 정지{'\n'}
                        • <Text style={styles.boldText}>적극 모드</Text>: 시장 국면 필터 없이 개별 종목 조건을 확인합니다.
                      </Text>
                      <Text style={styles.beginnerExplanation}>쉽게 말해: 안전 모드에서는 시장 전체 흐름이 약할 때 새 진입 알림을 잠시 막습니다. 익절·손절 알림에는 적용되지 않습니다.</Text>
                    </View>
                  )}
                </View>
              </View>

              {/* 시뮬레이션 분석 & 인터랙티브 SVG 차트 카드 */}
              <View style={styles.card}>
                <Text style={styles.cardTitle}>과거 시세 백테스트 & 성과 차트</Text>
                <Text style={styles.cardDesc}>
                  Yahoo Finance 조정 일봉에 현재 룰을 적용합니다. 종가에서 신호를 판정하고 다음 거래일 시가에 진입하는 방식으로 계산합니다.
                </Text>

                <View style={styles.sectionControlGroup}>
                  <View style={styles.modeToggleHeader}>
                    <Text style={styles.subControlLabel}>📅 검증 기간 설정</Text>
                    <View style={styles.modeBtnGroup}>
                      <TouchableOpacity
                        style={[styles.modeBtn, dateMode === 'custom' && styles.modeBtnActive]}
                        onPress={() => { invalidateBacktest(); setDateMode('custom'); }}
                      >
                        <Text style={[styles.modeBtnText, dateMode === 'custom' && styles.modeBtnTextActive]}>
                          직접 날짜 지정
                        </Text>
                      </TouchableOpacity>
                      <TouchableOpacity
                        style={[styles.modeBtn, dateMode === 'preset' && styles.modeBtnActive]}
                        onPress={() => { invalidateBacktest(); setDateMode('preset'); }}
                      >
                        <Text style={[styles.modeBtnText, dateMode === 'preset' && styles.modeBtnTextActive]}>
                          간편 선택
                        </Text>
                      </TouchableOpacity>
                    </View>
                  </View>

                  {dateMode === 'custom' ? (
                    <View style={styles.customDateContainer}>
                      <View style={styles.dateInputWrapper}>
                        <Text style={styles.dateLabel}>시작일</Text>
                        <PlatformInput
                          inputType="date"
                          value={startDate}
                          onValueChange={(value) => { invalidateBacktest(); setStartDate(value); }}
                          webStyle={{
                            width: '100%',
                            boxSizing: 'border-box',
                            padding: '7px 8px',
                            border: '1px solid #cbd5e1',
                            borderRadius: '6px',
                            backgroundColor: '#ffffff',
                            color: '#1e293b',
                            fontSize: '12px',
                            outline: 'none',
                          }}
                        />
                      </View>
                      <Text style={styles.dateSeparator}>~</Text>
                      <View style={styles.dateInputWrapper}>
                        <Text style={styles.dateLabel}>종료일</Text>
                        <PlatformInput
                          inputType="date"
                          value={endDate}
                          onValueChange={(value) => { invalidateBacktest(); setEndDate(value); }}
                          webStyle={{
                            width: '100%',
                            boxSizing: 'border-box',
                            padding: '7px 8px',
                            border: '1px solid #cbd5e1',
                            borderRadius: '6px',
                            backgroundColor: '#ffffff',
                            color: '#1e293b',
                            fontSize: '12px',
                            outline: 'none',
                          }}
                        />
                      </View>
                    </View>
                  ) : (
                    <View style={styles.rangeBtnGroup}>
                      {(['3M', '6M', '1Y', '3Y', 'ALL'] as const).map((r) => (
                        <TouchableOpacity
                          key={r}
                          style={[styles.rangeBtn, customRange === r && styles.rangeBtnActive]}
                          onPress={() => { invalidateBacktest(); setCustomRange(r); }}
                        >
                          <Text style={[styles.rangeBtnText, customRange === r && styles.rangeBtnTextActive]}>
                            {r}
                          </Text>
                        </TouchableOpacity>
                      ))}
                    </View>
                  )}

                  {dateMode === 'custom' && (
                    <Text style={styles.dateCalcInfo}>
                      선택 기간: {startDate} ~ {endDate} (총 {customDaysDiff}일간)
                    </Text>
                  )}
                  {dateMode === 'preset' && (
                    <Text style={styles.dateCalcInfo}>
                      백테스트 기간: {resolveBacktestDates().startDate} ~ {resolveBacktestDates().endDate}
                    </Text>
                  )}
                </View>

                {/* 예시 장 드롭다운 */}
                <View style={styles.sectionControlGroup}>
                  <Text style={styles.subControlLabel}>📉 역사적 예시 장(Crisis Period) 선택</Text>

                  <TouchableOpacity
                    style={styles.dropdownToggle}
                    onPress={() => setIsPresetOpen(!isPresetOpen)}
                  >
                    <View style={{ flex: 1 }}>
                      <Text style={styles.dropdownSelectedTitle}>{selectedPreset.name}</Text>
                      <Text style={styles.dropdownSelectedPeriod}>{selectedPreset.period}</Text>
                    </View>
                    <Text style={styles.dropdownArrow}>{isPresetOpen ? '▲' : '▼'}</Text>
                  </TouchableOpacity>

                  {isPresetOpen && (
                    <View style={styles.dropdownMenu}>
                      {MARKET_CRISIS_PRESETS.map((preset) => {
                        const isSelected = selectedPreset.id === preset.id;
                        return (
                          <TouchableOpacity
                            key={preset.id}
                            style={[styles.dropdownItem, isSelected && styles.dropdownItemActive]}
                            onPress={() => {
                              invalidateBacktest();
                              setSelectedPreset(preset);
                              setStartDate(preset.startDate);
                              setEndDate(preset.endDate);
                              setDateMode('custom');
                              setIsPresetOpen(false);
                            }}
                          >
                            <View style={styles.dropdownItemHeader}>
                              <Text style={[styles.dropdownItemTitle, isSelected && styles.dropdownItemTitleActive]}>
                                {preset.name}
                              </Text>
                              <Text style={styles.dropdownItemPeriod}>{preset.period}</Text>
                            </View>
                            <Text style={styles.dropdownItemDesc}>{preset.desc}</Text>
                          </TouchableOpacity>
                        );
                      })}
                    </View>
                  )}
                </View>

                <TouchableOpacity
                  style={[styles.primaryBtn, backtestLoading && { backgroundColor: '#94a3b8' }]}
                  onPress={handleRunBacktest}
                  disabled={backtestLoading}
                >
                  {backtestLoading ? <ActivityIndicator color="#ffffff" /> : (
                    <Text style={styles.primaryBtnText}>선택 종목 {selectedStocks.filter((ticker) => ticker !== 'CASH').length}개 · 실제 과거 시세로 백테스트 실행</Text>
                  )}
                </TouchableOpacity>
                {backtestError ? <Text style={styles.monitorErrorText}>{backtestError}</Text> : null}
                {backtestResult ? (
                  <Text style={styles.dateCalcInfo}>
                    요청 기간 {backtestResult.startDate} ~ {backtestResult.endDate} · 실제 데이터 {backtestResult.actualStartDate} ~ {backtestResult.actualEndDate}
                  </Text>
                ) : null}

                <SimulationChart result={backtestResult} />

                {/* 실제 백테스트 결과 지표 */}
                <View style={styles.statGrid}>
                  <View style={styles.statBox}>
                    <Text style={styles.statLabel}>누적 수익률</Text>
                    <Text style={[styles.statNum, (backtestResult?.totalReturn ?? 0) > 0 ? styles.textBlue : styles.textDark]}>
                      {backtestResult ? `${backtestResult.totalReturn > 0 ? '+' : ''}${backtestResult.totalReturn.toFixed(2)}%` : '실행 전'}
                    </Text>
                  </View>
                  <View style={styles.statBox}>
                    <Text style={styles.statLabel}>최대 낙폭 (MDD)</Text>
                    <Text style={styles.statNum}>{backtestResult ? `${backtestResult.mdd === 0 ? '' : '-'}${backtestResult.mdd.toFixed(2)}%` : '실행 전'}</Text>
                  </View>
                  <View style={styles.statBox}>
                    <Text style={styles.statLabel}>청산 승률</Text>
                    <Text style={styles.statNum}>{backtestResult?.winRate != null ? `${backtestResult.winRate.toFixed(1)}%` : backtestResult ? '청산 거래 없음' : '실행 전'}</Text>
                  </View>
                  <View style={styles.statBox}>
                    <Text style={styles.statLabel}>진입 / 청산 완료</Text>
                    <Text style={styles.statNum}>{backtestResult ? `${backtestResult.tradeCount} / ${backtestResult.closedTradeCount}` : '실행 전'}</Text>
                  </View>
                </View>
                {backtestResult ? (
                  <View style={styles.backtestDetails}>
                    <Text style={styles.monitorEventHeading}>시장 비교 및 진입 보류</Text>
                    <Text style={styles.monitorEventText}>벤치마크 수익률 {backtestResult.benchmarkReturn > 0 ? '+' : ''}{backtestResult.benchmarkReturn.toFixed(2)}% · 안전 필터 진입 보류 {backtestResult.blockedEntryCount}회</Text>
                    <Text style={styles.monitorEventHeading}>가상 거래 내역</Text>
                    {backtestResult.trades.length > 0 ? backtestResult.trades.map((trade, index) => (
                      <Text key={`${trade.ticker}-${trade.entryDate}-${index}`} style={styles.monitorEventText}>
                        {trade.name} ({trade.ticker}) · 진입 {trade.entryDate} {trade.entryPrice.toFixed(2)} · {trade.status === 'closed' ? `청산 ${trade.exitDate} ${trade.exitPrice?.toFixed(2)} (${trade.exitReason === 'take_profit' ? '익절' : '손절'})` : `기간 종료 시 보유 (${trade.returnPct > 0 ? '+' : ''}${trade.returnPct.toFixed(2)}%)`}
                      </Text>
                    )) : <Text style={styles.monitorEventText}>선택 기간에 진입 조건을 충족한 거래가 없습니다.</Text>}
                    <Text style={styles.monitorEventHeading}>계산 가정</Text>
                    {backtestResult.assumptions.map((assumption, index) => (
                      <Text key={`assumption-${index}`} style={styles.monitorEventText}>• {assumption}</Text>
                    ))}
                  </View>
                ) : null}

                <TouchableOpacity
                  style={[
                    styles.primaryBtn,
                    selectedStocks.length === 0 && { backgroundColor: '#94a3b8' },
                  ]}
                  onPress={handleDeployRule}
                  disabled={selectedStocks.length === 0}
                >
                  <Text style={styles.primaryBtnText}>
                    {selectedStocks.length === 0
                      ? '종목을 선택해주세요'
                      : `[${selectedStocks.length}개 종목 샌드박스] 실전 5대 룰 감시 등록 →`}
                  </Text>
                </TouchableOpacity>
              </View>
            </View>
          )}

          {/* TAB 3: 샌드박스 & 시그널 모니터 */}
          {activeTab === 'sandbox' && (
            <View>
              <View style={styles.card}>
                <Text style={styles.cardTitle}>시세 감시 및 알림</Text>
                <Text style={styles.cardDesc}>
                  Yahoo Finance 참고 시세를 서버가 {formatMonitorInterval(monitorPollSeconds)}마다 확인합니다. 알림 조건은 감시 중인 종목의 평단가와 설정 룰을 기준으로 계산하며, 실제 주문은 전송하지 않습니다.
                </Text>
                <View style={styles.monitorStatusRow}>
                  <Text style={monitorConnected ? styles.monitorConnected : styles.monitorDisconnected}>
                    {monitorConnected ? '● 서버 감시 연결됨' : '● 서버 감시 연결 안 됨'}
                  </Text>
                  <Text style={styles.monitorSubText}>시세 조회: {formatMonitorInterval(monitorPollSeconds)} 간격</Text>
                </View>
                {!monitorConnected && monitorError ? (
                  <Text style={styles.monitorErrorText}>{monitorError}</Text>
                ) : null}
                <View style={styles.monitorActions}>
                  {Platform.OS === 'web' ? (
                    <TouchableOpacity style={styles.monitorActionBtn} onPress={handleRequestBrowserNotifications}>
                      <Text style={styles.monitorActionText}>
                        {browserNotificationPermission === 'granted' ? '브라우저 알림 허용됨' : '브라우저 알림 허용'}
                      </Text>
                    </TouchableOpacity>
                  ) : null}
                  <TouchableOpacity style={styles.monitorActionBtn} onPress={handleTestSandboxNotification}>
                    <Text style={styles.monitorActionText}>알림 테스트</Text>
                  </TouchableOpacity>
                </View>
                {sandboxEvents.length > 0 ? (
                  <View style={styles.monitorEventList}>
                    <Text style={styles.monitorEventHeading}>최근 감지된 조건</Text>
                    {sandboxEvents.slice(0, 5).map((event) => (
                      <Text key={event.id} style={styles.monitorEventText}>
                        {new Date(event.createdAt).toLocaleString()} · {event.message}
                      </Text>
                    ))}
                  </View>
                ) : null}
                {sandboxAuditLogs.length > 0 ? (
                  <View style={styles.monitorEventList}>
                    <Text style={styles.monitorEventHeading}>전략 판단 기록 (최근 5건)</Text>
                    {sandboxAuditLogs.slice(0, 5).map((log) => (
                      <Text key={log.id} style={styles.monitorEventText}>
                        {new Date(log.createdAt).toLocaleString()} · {log.tickerName} ({log.ticker}) · {log.decision === 'blocked_by_market_filter' ? '안전 필터로 보류' : log.signalType === 'test' ? '테스트 알림' : '알림 등록'} · {log.message}
                      </Text>
                    ))}
                  </View>
                ) : null}
              </View>

              <View style={styles.card}>
                <Text style={styles.cardTitle}>가동 중인 샌드박스 ({deployedRules.length})</Text>
                <Text style={styles.cardDesc}>
                  설정된 기준 도달 시 알림이 발송되며, 실제 주문은 사용자가 증권사 앱에서 직접 실행합니다.
                </Text>

                {deployedRules.length === 0 ? (
                  <View style={styles.emptyContainer}>
                    <Text style={styles.emptyText}>현재 등록된 샌드박스가 없습니다.</Text>
                    <TouchableOpacity
                      style={[styles.primaryBtn, { marginTop: 12, paddingHorizontal: 16 }]}
                      onPress={() => setActiveTab('builder')}
                    >
                      <Text style={styles.primaryBtnText}>새 룰 등록하러 가기</Text>
                    </TouchableOpacity>
                  </View>
                ) : (
                  deployedRules.map((rule) => (
                    <View key={rule.id} style={styles.ruleCard}>
                      <View style={styles.ruleCardHeader}>
                        <View style={{ flex: 1, marginRight: 8 }}>
                          <Text style={styles.ruleCardTitle}>{rule.name}</Text>
                          <Text style={styles.ruleTargetsText}>대상 종목: {rule.targets ? rule.targets.join(', ') : '종목'}</Text>
                        </View>
                        <View style={styles.headerRightActions}>
                          <View style={styles.statusBadge}>
                            <Text style={styles.statusBadgeText}>● {rule.status}</Text>
                          </View>
                          <TouchableOpacity
                            style={styles.deleteRuleBtn}
                            onPress={() => handleDeleteRule(rule.id, rule.name)}
                          >
                            <Text style={styles.deleteRuleBtnText}>삭제</Text>
                          </TouchableOpacity>
                        </View>
                      </View>
                      <Text style={styles.ruleSpec}>
                        5대 룰: {rule.sliderSummary}
                      </Text>
                      {rule.monitoredTargets.map((target) => (
                        <View key={target.ticker} style={styles.quoteRow}>
                          <Text style={styles.quoteText}>
                            {target.name} ({target.ticker}): {target.currentPrice === null
                              ? '시세 조회 대기 중'
                              : `${target.currentPrice.toLocaleString()} ${target.currency || ''}`}
                            {target.rsi14 !== undefined && target.rsi14 !== null
                              ? ` · RSI(14) ${target.rsi14.toFixed(1)}`
                              : ''}
                          </Text>
                          {target.quoteError ? (
                            <Text style={styles.monitorErrorText}>{target.quoteError}</Text>
                          ) : null}
                          {target.checkedAt ? (
                            <Text style={styles.quoteUpdatedText}>
                              마지막 확인 {new Date(target.checkedAt).toLocaleTimeString()}
                            </Text>
                          ) : null}
                        </View>
                      ))}
                      <View style={styles.signalBanner}>
                        <Text style={styles.signalTitle}>모니터링 상태</Text>
                        <Text style={styles.signalText}>{rule.lastSignal}</Text>
                      </View>
                    </View>
                  ))
                )}
              </View>
            </View>
          )}

          {/* TAB 4: 소셜 랭킹 리더보드 */}
          {activeTab === 'social' && (
            <View>
              {/* 내 샌드박스 랭킹에 등록하기 카드 */}
              <View style={styles.card}>
                <Text style={styles.cardTitle}>📢 내 샌드박스 성과 랭킹에 등록하기</Text>
                <Text style={styles.cardDesc}>
                  현재 감시 중인 내 샌드박스를 커뮤니티 리더보드에 공유하고 다른 유저들에게 피드백과 좋아요(❤️)를 받아보세요.
                </Text>

                {deployedRules.length === 0 ? (
                  <Text style={styles.emptyText}>등록할 샌드박스가 없습니다. 먼저 [2. 룰 빌더]에서 룰을 등록하세요.</Text>
                ) : (
                  <View style={styles.shareBox}>
                    <Text style={styles.shareLabel}>등록할 샌드박스 선택:</Text>
                    <ScrollView horizontal showsHorizontalScrollIndicator={false} style={{ marginBottom: 10 }}>
                      {deployedRules.map((rule) => {
                        const isChosen = (selectedSandboxToShare || deployedRules[0].id) === rule.id;
                        return (
                          <TouchableOpacity
                            key={rule.id}
                            style={[styles.shareRuleChip, isChosen && styles.shareRuleChipActive]}
                            onPress={() => setSelectedSandboxToShare(rule.id)}
                          >
                            <Text style={[styles.shareRuleChipText, isChosen && styles.shareRuleChipTextActive]}>
                              {rule.name}
                            </Text>
                          </TouchableOpacity>
                        );
                      })}
                    </ScrollView>

                    <Text style={styles.shareLabel}>한 줄 전략 소개 코멘트:</Text>
                    <PlatformInput
                      inputType="text"
                      placeholder="예: 폭락장에서도 살아남은 3분할 역추세 스윙 전략"
                      value={shareComment}
                      onValueChange={setShareComment}
                      shareField
                    />

                    <TouchableOpacity style={styles.publishBtn} onPress={handlePublishToLeaderboard}>
                      <Text style={styles.publishBtnText}>리더보드에 내 샌드박스 등록하기 ✨</Text>
                    </TouchableOpacity>
                  </View>
                )}
              </View>

              {/* 랭킹 리더보드 카드 */}
              <View style={styles.card}>
                <View style={styles.stockHeaderRow}>
                  <Text style={styles.cardTitle}>🏆 전략 공유 보드</Text>
                  <Text style={styles.stockCountBadge}>{sortedLeaderboard.length}개 전략</Text>
                </View>
                <Text style={styles.cardDesc}>
                  등록된 전략을 이 기기에서 확인합니다. 샘플 성과는 표시하지 않으며, 공개 사용자 간 실시간 공유는 아직 제공하지 않습니다.
                </Text>

                <View style={styles.rankFilterRow}>
                  <TouchableOpacity
                    style={[styles.rankFilterBtn, rankSortBy === 'return' && styles.rankFilterBtnActive]}
                    onPress={() => setRankSortBy('return')}
                  >
                    <Text style={[styles.rankFilterBtnText, rankSortBy === 'return' && styles.rankFilterBtnTextActive]}>
                      수익률순
                    </Text>
                  </TouchableOpacity>
                  <TouchableOpacity
                    style={[styles.rankFilterBtn, rankSortBy === 'balanced' && styles.rankFilterBtnActive]}
                    onPress={() => setRankSortBy('balanced')}
                  >
                    <Text style={[styles.rankFilterBtnText, rankSortBy === 'balanced' && styles.rankFilterBtnTextActive]}>
                      손익비 우수순 (안정적 고수익)
                    </Text>
                  </TouchableOpacity>
                  <TouchableOpacity
                    style={[styles.rankFilterBtn, rankSortBy === 'likes' && styles.rankFilterBtnActive]}
                    onPress={() => setRankSortBy('likes')}
                  >
                    <Text style={[styles.rankFilterBtnText, rankSortBy === 'likes' && styles.rankFilterBtnTextActive]}>
                      좋아요순
                    </Text>
                  </TouchableOpacity>
                </View>

                {sortedLeaderboard.length === 0 ? (
                  <Text style={styles.emptyText}>아직 등록된 전략이 없습니다. 룰 빌더에서 전략을 만든 뒤 여기에 추가할 수 있습니다.</Text>
                ) : sortedLeaderboard.map((item, idx) => (
                  <View key={item.id} style={styles.leaderCard}>
                    <View style={styles.leaderCardHeaderRow}>
                      <View style={styles.leaderTitleContainer}>
                        <View style={{ flexDirection: 'row', alignItems: 'center', gap: 6 }}>
                          <Text style={styles.rankNumberText}>#{idx + 1}</Text>
                          <Text style={styles.ruleCardTitle} numberOfLines={1}>{item.title}</Text>
                        </View>
                        <Text style={styles.authorText}>
                          {item.author} · {item.targetTicker} ({item.trackedDays}일 추적)
                        </Text>
                        <Text style={styles.leaderSummaryTagText} numberOfLines={1}>
                          {item.summaryTag}
                        </Text>
                      </View>

                      <TouchableOpacity style={styles.forkCompactBtn} onPress={() => handleFork(item)}>
                        <Text style={styles.forkCompactBtnText}>룰 복사</Text>
                      </TouchableOpacity>
                    </View>

                    <View style={styles.leaderFooterRow}>
                      <View style={styles.statItemMini}>
                        <Text style={styles.smallStatLabel}>실전 수익률</Text>
                        <Text style={[styles.smallStatVal, styles.textBlue]}>+{item.forwardReturn}%</Text>
                      </View>
                      <View style={styles.statItemMini}>
                        <Text style={styles.smallStatLabel}>방어 MDD</Text>
                        <Text style={styles.smallStatVal}>-{item.mdd}%</Text>
                      </View>
                      <View style={styles.statItemMini}>
                        <Text style={styles.smallStatLabel}>승률</Text>
                        <Text style={styles.smallStatVal}>{item.winRate}%</Text>
                      </View>

                      <TouchableOpacity
                        style={[styles.heartBtn, item.isLiked && styles.heartBtnActive]}
                        onPress={() => handleToggleLike(item.id)}
                      >
                        <Text style={styles.heartIcon}>{item.isLiked ? '❤️' : '🤍'}</Text>
                        <Text style={[styles.heartCountText, item.isLiked && styles.heartCountTextActive]}>
                          {item.likes}
                        </Text>
                      </TouchableOpacity>
                    </View>
                  </View>
                ))}
              </View>
            </View>
          )}
        </ScrollView>
      </View>
    </SafeAreaView>
  );
}

// ==========================================
// 10. 통합 스타일시트
// ==========================================
const htmlInputStyle: React.CSSProperties = {
  width: '100%',
  padding: '7px 8px',
  border: '1px solid #cbd5e1',
  borderRadius: 6,
  fontSize: 12,
  outline: 'none',
  boxSizing: 'border-box',
  backgroundColor: '#ffffff',
};

const htmlRangeInputStyle: React.CSSProperties = {
  width: '100%',
  height: 8,
  borderRadius: 4,
  backgroundColor: '#e2e8f0',
  accentColor: '#2563eb',
  cursor: 'pointer',
  outline: 'none',
  boxSizing: 'border-box',
};

const htmlShareInputStyle: React.CSSProperties = {
  width: '100%',
  padding: '8px 10px',
  border: '1px solid #cbd5e1',
  borderRadius: 6,
  fontSize: 12,
  outline: 'none',
  boxSizing: 'border-box',
  backgroundColor: '#ffffff',
  marginBottom: 10,
};

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
    backgroundColor: '#eef2f7',
  },
  platformInput: {
    width: '100%',
    minHeight: 38,
    paddingHorizontal: 9,
    paddingVertical: 7,
    borderWidth: 1,
    borderColor: '#cbd5e1',
    borderRadius: 6,
    backgroundColor: '#ffffff',
    color: '#1e293b',
    fontSize: 13,
  },
  platformSlider: {
    width: '100%',
    height: 40,
  },
  dialogOverlay: {
    flex: 1,
    justifyContent: 'center',
    padding: 24,
    backgroundColor: 'rgba(15, 23, 42, 0.45)',
  },
  dialogCard: {
    gap: 14,
    padding: 20,
    borderRadius: 16,
    backgroundColor: '#ffffff',
  },
  dialogTitle: {
    color: '#142640',
    fontSize: 17,
    fontWeight: '800',
  },
  dialogActions: {
    flexDirection: 'row',
    justifyContent: 'flex-end',
    gap: 8,
  },
  disabledButton: {
    opacity: 0.65,
  },
  quoteHintText: {
    color: '#64748b',
    fontSize: 11,
    lineHeight: 16,
  },
  quoteErrorText: {
    color: '#b45309',
    fontSize: 10,
    marginTop: 3,
  },
  container: {
    flex: 1,
    maxWidth: 640,
    width: '100%',
    alignSelf: 'center',
    backgroundColor: '#f5f7fb',
  },
  header: {
    minHeight: 76,
    paddingHorizontal: 18,
    paddingVertical: 12,
    backgroundColor: '#ffffff',
    borderBottomWidth: 1,
    borderBottomColor: '#e7ebf2',
    flexDirection: 'row',
    alignItems: 'center',
    gap: 11,
  },
  headerLogo: {
    color: '#0f172a',
    fontSize: 19,
    fontWeight: '800',
    letterSpacing: -0.3,
  },
  headerSub: {
    color: '#68758a',
    fontSize: 11,
    marginTop: 2,
  },
  brandMark: {
    width: 38,
    height: 38,
    borderRadius: 13,
    backgroundColor: '#12233f',
    alignItems: 'center',
    justifyContent: 'center',
  },
  brandMarkText: { color: '#ffffff', fontSize: 18, fontWeight: '800' },
  headerCopy: { flex: 1 },
  headerEyebrow: { color: '#142640', fontSize: 12, fontWeight: '800', letterSpacing: 1.1 },
  headerStatus: { flexDirection: 'row', alignItems: 'center', gap: 6, backgroundColor: '#eef8f3', paddingHorizontal: 9, paddingVertical: 6, borderRadius: 20 },
  headerStatusDot: { width: 6, height: 6, borderRadius: 3, backgroundColor: '#18a878' },
  headerStatusText: { color: '#167653', fontSize: 10, fontWeight: '700' },
  logoutButton: { paddingHorizontal: 10, paddingVertical: 7, borderRadius: 10, backgroundColor: '#f1f4f8' },
  logoutButtonText: { color: '#52627a', fontSize: 10, fontWeight: '700' },
  loginScreen: { flex: 1, justifyContent: 'center', alignItems: 'center', padding: 22, backgroundColor: '#f2f5f9' },
  loginCard: { width: '100%', maxWidth: 420, backgroundColor: '#ffffff', borderRadius: 24, padding: 26, borderWidth: 1, borderColor: '#e4eaf2', shadowColor: '#152743', shadowOffset: { width: 0, height: 8 }, shadowOpacity: 0.08, shadowRadius: 24 },
  loginBrandMark: { width: 46, height: 46, borderRadius: 16, backgroundColor: '#12233f', alignItems: 'center', justifyContent: 'center', marginBottom: 22 },
  loginBrandMarkText: { color: '#ffffff', fontSize: 21, fontWeight: '800' },
  loginEyebrow: { color: '#52709a', fontSize: 10, fontWeight: '800', letterSpacing: 1.4 },
  loginTitle: { color: '#172a45', fontSize: 21, fontWeight: '800', marginTop: 8 },
  loginDescription: { color: '#748197', fontSize: 13, lineHeight: 19, marginTop: 8, marginBottom: 22 },
  loginInput: { height: 49, borderWidth: 1, borderColor: '#d9e1ec', borderRadius: 12, paddingHorizontal: 14, color: '#172a45', fontSize: 14, backgroundColor: '#fbfcfe' },
  loginError: { color: '#c43f4b', fontSize: 12, marginTop: 9 },
  loginButton: { minHeight: 48, alignItems: 'center', justifyContent: 'center', borderRadius: 12, backgroundColor: '#172d4c', marginTop: 14 },
  loginButtonDisabled: { opacity: 0.6 },
  loginButtonText: { color: '#ffffff', fontSize: 13, fontWeight: '700' },
  loginFootnote: { color: '#8a96a8', fontSize: 10, textAlign: 'center', lineHeight: 15, marginTop: 15 },
  syncWarning: { marginHorizontal: 16, marginTop: 10, padding: 11, borderRadius: 12, backgroundColor: '#fff7e6', borderWidth: 1, borderColor: '#f5ddb0' },
  syncWarningTitle: { color: '#8a5a11', fontSize: 11, fontWeight: '800' },
  syncWarningText: { color: '#8a6a38', fontSize: 10, lineHeight: 15, marginTop: 3 },
  overviewCard: {
    backgroundColor: '#12233f',
    borderRadius: 20,
    padding: 20,
    marginBottom: 4,
    overflow: 'hidden',
  },
  overviewTopline: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 22 },
  overviewEyebrow: { color: '#9db2d0', fontSize: 10, fontWeight: '800', letterSpacing: 1.2, marginBottom: 5 },
  overviewTitle: { color: '#ffffff', fontSize: 17, fontWeight: '700' },
  overviewIcon: { width: 34, height: 34, borderRadius: 12, backgroundColor: 'rgba(255,255,255,0.12)', alignItems: 'center', justifyContent: 'center' },
  overviewIconText: { color: '#a9c4ed', fontSize: 20, fontWeight: '700' },
  overviewMetricLabel: { color: '#aebbd0', fontSize: 12, fontWeight: '500' },
  overviewMetric: { color: '#ffffff', fontSize: 36, lineHeight: 43, fontWeight: '800', letterSpacing: -1.1, marginTop: 3 },
  overviewMetricNegative: { color: '#ff9a9a' },
  overviewFootnote: { color: '#91a2bb', fontSize: 10, marginTop: 3 },
  overviewDivider: { height: 1, backgroundColor: 'rgba(255,255,255,0.14)', marginVertical: 18 },
  overviewStats: { flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between' },
  overviewStatLabel: { color: '#9db2d0', fontSize: 10, marginBottom: 5 },
  overviewStatValue: { color: '#ffffff', fontSize: 15, fontWeight: '700' },
  overviewStatUnit: { color: '#c2cee0', fontSize: 10, fontWeight: '500' },
  overviewStatRule: { width: 1, height: 27, backgroundColor: 'rgba(255,255,255,0.16)' },
  tabCount: { color: '#63718a', fontSize: 10, fontWeight: '700' },
  tabCountActive: { color: '#ffffff' },
  tabBarContent: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 14,
    paddingVertical: 10,
  },
  tabBar: {
    backgroundColor: '#ffffff',
    borderBottomWidth: 1,
    borderBottomColor: '#e7ebf2',
    flexGrow: 0,
  },
  tabItem: {
    minHeight: 38,
    paddingVertical: 9,
    paddingHorizontal: 13,
    alignItems: 'center',
    justifyContent: 'center',
    borderRadius: 12,
    backgroundColor: '#f5f7fb',
  },
  tabItemActive: {
    backgroundColor: '#142640',
  },
  tabText: {
    color: '#66748a',
    fontSize: 12,
    fontWeight: '700',
  },
  tabTextActive: {
    color: '#ffffff',
    fontWeight: '700',
  },
  content: {
    paddingHorizontal: 16,
    paddingTop: 18,
    paddingBottom: 36,
    gap: 12,
  },
  card: {
    backgroundColor: '#ffffff',
    borderRadius: 16,
    padding: 17,
    marginBottom: 14,
    borderWidth: 1,
    borderColor: '#e7ebf2',
    shadowColor: '#172b4d',
    shadowOffset: { width: 0, height: 3 },
    shadowOpacity: 0.045,
    shadowRadius: 8,
  },
  cardTitle: {
    color: '#0f172a',
    fontSize: 16,
    fontWeight: '700',
    marginBottom: 4,
  },
  cardDesc: {
    color: '#64748b',
    fontSize: 13,
    lineHeight: 18,
    marginBottom: 16,
  },
  portfolioNavHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 12,
  },
  createPortBtn: {
    backgroundColor: '#2563eb',
    paddingHorizontal: 10,
    paddingVertical: 5,
    borderRadius: 6,
  },
  createPortBtnText: {
    color: '#ffffff',
    fontSize: 12,
    fontWeight: '700',
  },
  portfolioScroll: {
    flexDirection: 'row',
    paddingVertical: 4,
  },
  portfolioChip: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: '#f1f5f9',
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: 8,
    marginRight: 8,
    borderWidth: 1,
    borderColor: '#e2e8f0',
  },
  portfolioChipActive: {
    backgroundColor: '#eff6ff',
    borderColor: '#2563eb',
  },
  portfolioChipText: {
    fontSize: 13,
    color: '#64748b',
    fontWeight: '600',
  },
  portfolioChipTextActive: {
    color: '#2563eb',
    fontWeight: '700',
  },
  delPortIcon: {
    marginLeft: 6,
    paddingHorizontal: 4,
  },
  delPortIconText: {
    fontSize: 14,
    color: '#94a3b8',
    fontWeight: 'bold',
  },
  uploadBox: {
    borderWidth: 1.5,
    borderColor: '#cbd5e1',
    borderStyle: 'dashed',
    borderRadius: 10,
    padding: 24,
    alignItems: 'center',
    backgroundColor: '#f8fafc',
    cursor: 'pointer',
  },
  uploadIcon: {
    fontSize: 26,
    marginBottom: 6,
  },
  uploadPrompt: {
    color: '#2563eb',
    fontSize: 14,
    fontWeight: '600',
  },
  uploadSub: {
    color: '#94a3b8',
    fontSize: 12,
    marginTop: 4,
  },
  ocrLoadingBox: {
    backgroundColor: '#eff6ff',
    padding: 20,
    borderRadius: 8,
    alignItems: 'center',
    gap: 8,
  },
  ocrLoadingText: {
    color: '#1d4ed8',
    fontSize: 12,
    fontWeight: '600',
  },
  uploadSuccessBox: {
    backgroundColor: '#eff6ff',
    padding: 14,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: '#bfdbfe',
  },
  uploadSuccessBadge: {
    color: '#1d4ed8',
    fontWeight: '700',
    fontSize: 13,
  },
  uploadSuccessText: {
    color: '#3b82f6',
    fontSize: 12,
    marginTop: 6,
  },
  reUploadBtn: {
    backgroundColor: '#ffffff',
    paddingHorizontal: 8,
    paddingVertical: 4,
    borderRadius: 6,
    borderWidth: 1,
    borderColor: '#bfdbfe',
  },
  reUploadBtnText: {
    color: '#2563eb',
    fontSize: 11,
    fontWeight: '700',
  },
  manualAddBtn: {
    backgroundColor: '#eff6ff',
    paddingHorizontal: 10,
    paddingVertical: 4,
    borderRadius: 6,
    borderWidth: 1,
    borderColor: '#bfdbfe',
  },
  manualAddBtnText: {
    color: '#2563eb',
    fontSize: 12,
    fontWeight: '700',
  },
  editorBox: {
    backgroundColor: '#f8fafc',
    padding: 12,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: '#cbd5e1',
    marginBottom: 14,
  },
  editorTitle: {
    fontSize: 13,
    fontWeight: '700',
    color: '#1e293b',
    marginBottom: 10,
  },
  inputGrid: {
    flexDirection: 'row',
    gap: 8,
  },
  inputCol: {
    flex: 1,
  },
  inputLabel: {
    fontSize: 11,
    color: '#64748b',
    fontWeight: '600',
    marginBottom: 4,
  },
  editorBtnRow: {
    flexDirection: 'row',
    justifyContent: 'flex-end',
    gap: 8,
    marginTop: 12,
  },
  cancelBtn: {
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: 6,
    backgroundColor: '#e2e8f0',
  },
  cancelBtnText: {
    fontSize: 12,
    color: '#475569',
    fontWeight: '600',
  },
  saveBtn: {
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: 6,
    backgroundColor: '#2563eb',
  },
  saveBtnText: {
    fontSize: 12,
    color: '#ffffff',
    fontWeight: '700',
  },
  tableRowCard: {
    backgroundColor: '#ffffff',
    paddingVertical: 12,
    paddingHorizontal: 4,
    borderBottomWidth: 1,
    borderBottomColor: '#f1f5f9',
    gap: 8,
  },
  stockItemTopRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
  },
  stockName: {
    color: '#1e293b',
    fontSize: 14,
    fontWeight: '700',
  },
  stockTickerBadge: {
    color: '#64748b',
    backgroundColor: '#f1f5f9',
    paddingHorizontal: 5,
    paddingVertical: 1,
    borderRadius: 4,
    fontSize: 11,
    fontWeight: '600',
  },
  stockSectorText: {
    color: '#94a3b8',
    fontSize: 11,
    marginTop: 2,
  },
  stockPriceCol: {
    alignItems: 'flex-end',
  },
  returnBadge: {
    paddingHorizontal: 7,
    paddingVertical: 2,
    borderRadius: 4,
    marginBottom: 3,
  },
  returnBadgePos: {
    backgroundColor: '#fef2f2',
    borderWidth: 1,
    borderColor: '#fecaca',
  },
  returnBadgeNeg: {
    backgroundColor: '#eff6ff',
    borderWidth: 1,
    borderColor: '#bfdbfe',
  },
  returnBadgeZero: {
    backgroundColor: '#f1f5f9',
    borderWidth: 1,
    borderColor: '#e2e8f0',
  },
  returnBadgeText: {
    fontSize: 11,
    fontWeight: '700',
  },
  returnTextPos: {
    color: '#dc2626',
  },
  returnTextNeg: {
    color: '#2563eb',
  },
  returnTextZero: {
    color: '#64748b',
    fontSize: 11,
    fontWeight: '600',
  },
  stockSubPriceText: {
    color: '#64748b',
    fontSize: 11,
  },
  stockItemBottomRow: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 12,
    marginTop: 2,
  },
  weightVisualContainer: {
    flex: 1,
  },
  weightLabelRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 3,
  },
  weightLabelTitle: {
    fontSize: 11,
    color: '#64748b',
    fontWeight: '600',
  },
  weightLabelValue: {
    fontSize: 11,
    color: '#1e293b',
    fontWeight: '700',
  },
  weightTrack: {
    height: 6,
    backgroundColor: '#e2e8f0',
    borderRadius: 3,
    overflow: 'hidden',
  },
  weightFill: {
    height: '100%',
    backgroundColor: '#2563eb',
    borderRadius: 3,
  },
  itemActionGroup: {
    flexDirection: 'row',
    gap: 4,
  },
  editItemBtn: {
    backgroundColor: '#f1f5f9',
    paddingHorizontal: 7,
    paddingVertical: 4,
    borderRadius: 4,
    borderWidth: 1,
    borderColor: '#e2e8f0',
  },
  editItemBtnText: {
    fontSize: 11,
    color: '#475569',
    fontWeight: '600',
  },
  delItemBtn: {
    backgroundColor: '#fef2f2',
    paddingHorizontal: 7,
    paddingVertical: 4,
    borderRadius: 4,
    borderWidth: 1,
    borderColor: '#fecaca',
  },
  delItemBtnText: {
    fontSize: 11,
    color: '#ef4444',
    fontWeight: '600',
  },
  analysisHeaderRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 4,
  },
  aiBadge: {
    backgroundColor: '#f5f3ff',
    paddingHorizontal: 8,
    paddingVertical: 3,
    borderRadius: 12,
    borderWidth: 1,
    borderColor: '#ddd6fe',
  },
  aiBadgeText: {
    color: '#7c3aed',
    fontSize: 11,
    fontWeight: '700',
  },
  analysisGrid: {
    backgroundColor: '#f8fafc',
    borderRadius: 10,
    padding: 14,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: '#e2e8f0',
    gap: 12,
  },
  analysisItem: {
    paddingVertical: 2,
  },
  analysisItemLabel: {
    color: '#64748b',
    fontSize: 12,
    fontWeight: '600',
  },
  analysisItemValue: {
    color: '#0f172a',
    fontSize: 15,
    fontWeight: '700',
    marginTop: 2,
  },
  analysisItemSub: {
    color: '#94a3b8',
    fontSize: 11,
    marginTop: 1,
  },
  aiFeedbackContainer: {
    backgroundColor: '#faf5ff',
    borderWidth: 1,
    borderColor: '#e9d5ff',
    borderRadius: 10,
    padding: 14,
    marginBottom: 12,
  },
  aiFeedbackTitle: {
    fontSize: 13,
    fontWeight: '700',
    color: '#6b21a8',
    marginBottom: 8,
  },
  feedbackBulletRow: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    marginBottom: 6,
  },
  feedbackBullet: {
    fontSize: 12,
    color: '#7c3aed',
    marginRight: 6,
    lineHeight: 18,
  },
  feedbackBulletText: {
    flex: 1,
    fontSize: 12,
    color: '#4c1d95',
    lineHeight: 18,
  },
  legalDisclaimerBox: {
    backgroundColor: '#f1f5f9',
    padding: 10,
    borderRadius: 8,
    marginBottom: 14,
  },
  legalDisclaimerText: {
    fontSize: 11,
    color: '#64748b',
    lineHeight: 16,
  },
  primaryBtn: {
    backgroundColor: '#2563eb',
    paddingVertical: 12,
    borderRadius: 8,
    alignItems: 'center',
    marginTop: 4,
  },
  primaryBtnText: {
    color: '#ffffff',
    fontSize: 14,
    fontWeight: '700',
  },
  stockHeaderRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 4,
  },
  stockHeaderActions: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  stockCountBadge: {
    backgroundColor: '#eff6ff',
    color: '#2563eb',
    fontSize: 12,
    fontWeight: '700',
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: '#bfdbfe',
  },
  recomBadge: {
    backgroundColor: '#eff6ff',
    color: '#2563eb',
    fontSize: 11,
    fontWeight: '700',
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 10,
    borderWidth: 1,
    borderColor: '#bfdbfe',
  },
  builderPortScroll: {
    flexDirection: 'row',
    paddingVertical: 4,
  },
  builderPortChip: {
    backgroundColor: '#f1f5f9',
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: 8,
    marginRight: 8,
    borderWidth: 1,
    borderColor: '#cbd5e1',
  },
  builderPortChipActive: {
    backgroundColor: '#2563eb',
    borderColor: '#2563eb',
  },
  builderPortChipText: {
    fontSize: 12,
    color: '#475569',
    fontWeight: '600',
  },
  builderPortChipTextActive: {
    color: '#ffffff',
    fontWeight: '700',
  },
  linkedPortNoticeText: {
    fontSize: 11,
    color: '#2563eb',
    fontWeight: '600',
    marginTop: 2,
  },
  targetActionGroup: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  targetQuickBtn: {
    backgroundColor: '#f8fafc',
    paddingVertical: 3,
    paddingHorizontal: 6,
    borderRadius: 4,
    borderWidth: 1,
    borderColor: '#cbd5e1',
  },
  targetQuickBtnText: {
    fontSize: 10,
    color: '#475569',
    fontWeight: '600',
  },
  noStockWarningBox: {
    backgroundColor: '#fffbeb',
    padding: 14,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: '#fef3c7',
    marginVertical: 6,
    alignItems: 'center',
  },
  noStockWarningText: {
    fontSize: 12,
    color: '#b45309',
    textAlign: 'center',
    lineHeight: 18,
    marginBottom: 8,
  },
  goToOnboardBtn: {
    backgroundColor: '#d97706',
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: 6,
  },
  goToOnboardBtnText: {
    color: '#ffffff',
    fontSize: 11,
    fontWeight: '700',
  },
  chipRow: {
    flexDirection: 'row',
    gap: 8,
    marginTop: 6,
    flexWrap: 'wrap',
  },
  chip: {
    paddingVertical: 7,
    paddingHorizontal: 14,
    borderRadius: 20,
    backgroundColor: '#f1f5f9',
    borderWidth: 1,
    borderColor: '#e2e8f0',
  },
  chipActive: {
    backgroundColor: '#2563eb',
    borderColor: '#2563eb',
  },
  chipText: {
    color: '#475569',
    fontSize: 13,
    fontWeight: '500',
  },
  chipTextActive: {
    color: '#ffffff',
    fontWeight: '600',
  },
  presetStatusBadge: {
    fontSize: 11,
    color: '#059669',
    fontWeight: '700',
    backgroundColor: '#ecfdf5',
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 10,
  },
  presetBtnGrid: {
    flexDirection: 'row',
    gap: 8,
    marginTop: 6,
  },
  presetChoiceBtn: {
    flex: 1,
    backgroundColor: '#f8fafc',
    borderRadius: 8,
    padding: 10,
    alignItems: 'center',
    borderWidth: 1,
    borderColor: '#e2e8f0',
    cursor: 'pointer',
  },
  presetChoiceBtnActive: {
    backgroundColor: '#eff6ff',
    borderColor: '#2563eb',
    borderWidth: 2,
  },
  presetIcon: {
    fontSize: 18,
    marginBottom: 4,
  },
  presetTitle: {
    fontSize: 12,
    fontWeight: '700',
    color: '#334155',
    textAlign: 'center',
  },
  presetTitleActive: {
    color: '#2563eb',
  },
  presetSub: {
    fontSize: 10,
    color: '#94a3b8',
    marginTop: 2,
    textAlign: 'center',
  },
  fiveParamCard: {
    backgroundColor: '#f8fafc',
    borderRadius: 10,
    padding: 14,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: '#e2e8f0',
  },
  fiveParamHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
  },
  fiveParamTitle: {
    color: '#1e293b',
    fontSize: 14,
    fontWeight: '700',
  },
  fiveParamValueBadge: {
    backgroundColor: '#eff6ff',
    color: '#2563eb',
    fontSize: 12,
    fontWeight: '700',
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 6,
    borderWidth: 1,
    borderColor: '#bfdbfe',
  },
  sliderInputWrapper: {
    paddingVertical: 8,
    justifyContent: 'center',
  },
  labelEndpointsRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    marginBottom: 6,
  },
  endpointText: {
    fontSize: 11,
    color: '#64748b',
    fontWeight: '500',
  },
  endpointTextActive: {
    color: '#2563eb',
    fontWeight: '700',
  },
  detailToggleBtn: {
    alignSelf: 'flex-start',
    paddingVertical: 4,
    marginTop: 2,
  },
  detailToggleBtnText: {
    fontSize: 11,
    color: '#2563eb',
    fontWeight: '600',
  },
  detailBox: {
    backgroundColor: '#ffffff',
    padding: 10,
    borderRadius: 6,
    borderWidth: 1,
    borderColor: '#cbd5e1',
    marginTop: 6,
  },
  detailTitle: {
    fontSize: 11,
    fontWeight: '700',
    color: '#1e293b',
    marginBottom: 4,
  },
  detailText: {
    fontSize: 11,
    color: '#475569',
    lineHeight: 16,
  },
  beginnerExplanation: {
    fontSize: 11,
    color: '#1d4ed8',
    lineHeight: 16,
    backgroundColor: '#eff6ff',
    padding: 8,
    borderRadius: 6,
    marginTop: 8,
  },
  boldText: {
    fontWeight: '700',
    color: '#0f172a',
  },
  sectionControlGroup: {
    marginBottom: 16,
  },
  modeToggleHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 8,
  },
  subControlLabel: {
    fontSize: 13,
    fontWeight: '700',
    color: '#334155',
  },
  modeBtnGroup: {
    flexDirection: 'row',
    backgroundColor: '#f1f5f9',
    borderRadius: 6,
    padding: 2,
  },
  modeBtn: {
    paddingVertical: 4,
    paddingHorizontal: 8,
    borderRadius: 4,
  },
  modeBtnActive: {
    backgroundColor: '#ffffff',
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.05,
    shadowRadius: 1,
  },
  modeBtnText: {
    fontSize: 11,
    color: '#64748b',
    fontWeight: '500',
  },
  modeBtnTextActive: {
    color: '#2563eb',
    fontWeight: '700',
  },
  customDateContainer: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: '#f8fafc',
    padding: 10,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: '#e2e8f0',
    gap: 6,
    width: '100%',
    boxSizing: 'border-box',
    overflow: 'hidden',
  },
  dateInputWrapper: {
    flex: 1,
    minWidth: 0,
  },
  dateLabel: {
    fontSize: 11,
    color: '#64748b',
    marginBottom: 4,
    fontWeight: '600',
  },
  dateSeparator: {
    color: '#94a3b8',
    fontSize: 14,
    fontWeight: '600',
    marginTop: 16,
    paddingHorizontal: 2,
  },
  dateCalcInfo: {
    fontSize: 11,
    color: '#2563eb',
    fontWeight: '600',
    marginTop: 6,
    textAlign: 'right',
  },
  rangeBtnGroup: {
    flexDirection: 'row',
    backgroundColor: '#f1f5f9',
    borderRadius: 8,
    padding: 3,
    gap: 4,
  },
  rangeBtn: {
    flex: 1,
    paddingVertical: 7,
    alignItems: 'center',
    borderRadius: 6,
  },
  rangeBtnActive: {
    backgroundColor: '#ffffff',
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 1 },
    shadowOpacity: 0.08,
    shadowRadius: 2,
  },
  rangeBtnText: {
    fontSize: 12,
    fontWeight: '600',
    color: '#64748b',
  },
  rangeBtnTextActive: {
    color: '#2563eb',
    fontWeight: '700',
  },
  dropdownToggle: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    padding: 12,
    backgroundColor: '#f8fafc',
    borderWidth: 1,
    borderColor: '#cbd5e1',
    borderRadius: 8,
    cursor: 'pointer',
  },
  dropdownSelectedTitle: {
    fontSize: 13,
    fontWeight: '700',
    color: '#1e293b',
  },
  dropdownSelectedPeriod: {
    fontSize: 11,
    color: '#64748b',
    marginTop: 2,
  },
  dropdownArrow: {
    fontSize: 12,
    color: '#64748b',
    marginLeft: 8,
  },
  dropdownMenu: {
    marginTop: 6,
    borderWidth: 1,
    borderColor: '#e2e8f0',
    borderRadius: 8,
    backgroundColor: '#ffffff',
    overflow: 'hidden',
    shadowColor: '#000',
    shadowOffset: { width: 0, height: 2 },
    shadowOpacity: 0.06,
    shadowRadius: 4,
  },
  dropdownItem: {
    padding: 12,
    borderBottomWidth: 1,
    borderBottomColor: '#f1f5f9',
    cursor: 'pointer',
  },
  dropdownItemActive: {
    backgroundColor: '#eff6ff',
  },
  dropdownItemHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginBottom: 4,
  },
  dropdownItemTitle: {
    fontSize: 13,
    fontWeight: '600',
    color: '#334155',
  },
  dropdownItemTitleActive: {
    color: '#2563eb',
    fontWeight: '700',
  },
  dropdownItemPeriod: {
    fontSize: 11,
    color: '#94a3b8',
  },
  dropdownItemDesc: {
    fontSize: 11,
    color: '#64748b',
  },
  statGrid: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    marginVertical: 12,
    backgroundColor: '#f8fafc',
    padding: 14,
    borderRadius: 8,
    borderWidth: 1,
    borderColor: '#e2e8f0',
  },
  statBox: {
    alignItems: 'center',
  },
  statLabel: {
    color: '#64748b',
    fontSize: 11,
    marginBottom: 4,
  },
  statNum: {
    fontSize: 15,
    fontWeight: '700',
    color: '#0f172a',
  },
  textBlue: {
    color: '#2563eb',
  },
  textDark: {
    color: '#0f172a',
  },
  ruleCard: {
    backgroundColor: '#ffffff',
    borderRadius: 8,
    padding: 14,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: '#e2e8f0',
  },
  ruleCardHeader: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    marginBottom: 6,
  },
  ruleCardTitle: {
    color: '#0f172a',
    fontSize: 14,
    fontWeight: '700',
  },
  ruleTargetsText: {
    color: '#64748b',
    fontSize: 11,
    marginTop: 2,
  },
  headerRightActions: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
  },
  statusBadge: {
    backgroundColor: '#ecfdf5',
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 12,
  },
  statusBadgeText: {
    color: '#059669',
    fontSize: 11,
    fontWeight: '600',
  },
  deleteRuleBtn: {
    backgroundColor: '#fef2f2',
    paddingHorizontal: 8,
    paddingVertical: 2,
    borderRadius: 6,
    borderWidth: 1,
    borderColor: '#fecaca',
  },
  deleteRuleBtnText: {
    color: '#ef4444',
    fontSize: 11,
    fontWeight: '600',
  },
  emptyContainer: {
    alignItems: 'center',
    paddingVertical: 24,
  },
  emptyText: {
    color: '#94a3b8',
    fontSize: 13,
    textAlign: 'center',
    paddingVertical: 12,
  },
  ruleSpec: {
    color: '#64748b',
    fontSize: 12,
    marginBottom: 10,
    lineHeight: 18,
  },
  monitorStatusRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    flexWrap: 'wrap',
    gap: 6,
    marginTop: 6,
  },
  monitorConnected: {
    color: '#059669',
    fontSize: 12,
    fontWeight: '700',
  },
  monitorDisconnected: {
    color: '#dc2626',
    fontSize: 12,
    fontWeight: '700',
  },
  monitorSubText: {
    color: '#64748b',
    fontSize: 11,
  },
  monitorErrorText: {
    color: '#dc2626',
    fontSize: 11,
    marginTop: 4,
  },
  monitorActions: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
    marginTop: 10,
  },
  monitorActionBtn: {
    borderWidth: 1,
    borderColor: '#bfdbfe',
    borderRadius: 7,
    backgroundColor: '#eff6ff',
    paddingVertical: 8,
    paddingHorizontal: 12,
  },
  monitorActionText: {
    color: '#1d4ed8',
    fontSize: 12,
    fontWeight: '700',
  },
  monitorEventList: {
    marginTop: 12,
    borderTopWidth: 1,
    borderTopColor: '#e2e8f0',
    paddingTop: 9,
    gap: 5,
  },
  backtestDetails: {
    marginTop: 10,
    borderTopWidth: 1,
    borderTopColor: '#e2e8f0',
    paddingTop: 10,
    gap: 6,
  },
  monitorEventHeading: {
    fontSize: 12,
    fontWeight: '700',
    color: '#334155',
  },
  monitorEventText: {
    fontSize: 11,
    color: '#475569',
  },
  quoteRow: {
    backgroundColor: '#f8fafc',
    borderRadius: 6,
    padding: 8,
    marginBottom: 8,
  },
  quoteText: {
    fontSize: 12,
    fontWeight: '600',
    color: '#334155',
  },
  quoteUpdatedText: {
    fontSize: 10,
    color: '#94a3b8',
    marginTop: 3,
  },
  signalBanner: {
    backgroundColor: '#f8fafc',
    padding: 10,
    borderRadius: 6,
    borderLeftWidth: 3,
    borderLeftColor: '#2563eb',
  },
  signalTitle: {
    color: '#2563eb',
    fontSize: 11,
    fontWeight: '700',
  },
  signalText: {
    color: '#334155',
    fontSize: 12,
    marginTop: 2,
  },
  shareBox: {
    backgroundColor: '#f8fafc',
    borderRadius: 8,
    padding: 12,
    borderWidth: 1,
    borderColor: '#cbd5e1',
  },
  shareLabel: {
    fontSize: 11,
    color: '#64748b',
    fontWeight: '700',
    marginBottom: 6,
  },
  shareRuleChip: {
    backgroundColor: '#ffffff',
    paddingVertical: 6,
    paddingHorizontal: 12,
    borderRadius: 6,
    marginRight: 6,
    borderWidth: 1,
    borderColor: '#e2e8f0',
  },
  shareRuleChipActive: {
    backgroundColor: '#eff6ff',
    borderColor: '#2563eb',
  },
  shareRuleChipText: {
    fontSize: 12,
    color: '#475569',
  },
  shareRuleChipTextActive: {
    color: '#2563eb',
    fontWeight: '700',
  },
  publishBtn: {
    backgroundColor: '#2563eb',
    paddingVertical: 10,
    borderRadius: 6,
    alignItems: 'center',
  },
  publishBtnText: {
    color: '#ffffff',
    fontSize: 13,
    fontWeight: '700',
  },
  rankFilterRow: {
    flexDirection: 'row',
    gap: 6,
    marginBottom: 14,
    flexWrap: 'wrap',
  },
  rankFilterBtn: {
    paddingVertical: 6,
    paddingHorizontal: 10,
    borderRadius: 20,
    backgroundColor: '#f1f5f9',
    borderWidth: 1,
    borderColor: '#e2e8f0',
  },
  rankFilterBtnActive: {
    backgroundColor: '#2563eb',
    borderColor: '#2563eb',
  },
  rankFilterBtnText: {
    fontSize: 11,
    color: '#64748b',
    fontWeight: '600',
  },
  rankFilterBtnTextActive: {
    color: '#ffffff',
  },
  leaderCard: {
    backgroundColor: '#ffffff',
    borderRadius: 10,
    padding: 14,
    marginBottom: 12,
    borderWidth: 1,
    borderColor: '#e2e8f0',
  },
  leaderCardHeaderRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'flex-start',
    gap: 8,
  },
  leaderTitleContainer: {
    flex: 1,
    minWidth: 0,
  },
  rankNumberText: {
    fontSize: 14,
    fontWeight: '900',
    color: '#2563eb',
  },
  authorText: {
    color: '#94a3b8',
    fontSize: 11,
    marginTop: 2,
  },
  leaderSummaryTagText: {
    color: '#64748b',
    fontSize: 11,
    marginTop: 3,
  },
  forkCompactBtn: {
    flexShrink: 0,
    backgroundColor: '#eff6ff',
    paddingVertical: 6,
    paddingHorizontal: 10,
    borderRadius: 6,
    borderWidth: 1,
    borderColor: '#bfdbfe',
  },
  forkCompactBtnText: {
    color: '#1d4ed8',
    fontSize: 11,
    fontWeight: '700',
  },
  leaderFooterRow: {
    flexDirection: 'row',
    justifyContent: 'space-between',
    alignItems: 'center',
    marginTop: 12,
    paddingTop: 10,
    borderTopWidth: 1,
    borderTopColor: '#f1f5f9',
  },
  statItemMini: {
    alignItems: 'center',
  },
  smallStatLabel: {
    color: '#94a3b8',
    fontSize: 10,
  },
  smallStatVal: {
    color: '#0f172a',
    fontSize: 13,
    fontWeight: '700',
    marginTop: 2,
  },
  heartBtn: {
    flexDirection: 'row',
    alignItems: 'center',
    backgroundColor: '#f8fafc',
    paddingVertical: 4,
    paddingHorizontal: 8,
    borderRadius: 14,
    borderWidth: 1,
    borderColor: '#e2e8f0',
    gap: 4,
  },
  heartBtnActive: {
    backgroundColor: '#fef2f2',
    borderColor: '#fecaca',
  },
  heartIcon: {
    fontSize: 12,
  },
  heartCountText: {
    fontSize: 11,
    color: '#64748b',
    fontWeight: '700',
  },
  heartCountTextActive: {
    color: '#ef4444',
  },
});
