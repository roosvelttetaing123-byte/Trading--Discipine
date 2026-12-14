//+------------------------------------------------------------------+
//| TradingDiscipline.mq5                                            |
//| Helper for the Trading Discipline guard (blocker/guard.py).      |
//|                                                                  |
//| Every second it:                                                 |
//|  * reports balance, equity, open positions and the last 36h of   |
//|    deals to Common\Files\TradingDiscipline\feed_<login>.json     |
//|  * writes the last 90 days of deals to history_<login>.json       |
//|  * reads the guard's command_<login>.json. When your day is done (max    |
//|    trades, target or daily loss) and you open a NEW trade:       |
//|      - default: one pop-up warning, nothing is closed            |
//|      - only if "block_new_trades" is on in the guard's config:   |
//|        the new trade is closed in its first seconds and pending  |
//|        orders are deleted                                        |
//|    Trades that were already open are NEVER touched.              |
//| It never opens trades and never writes on your chart.            |
//| Attach it to ONE chart and leave it. Blocking also needs         |
//| "Algo Trading" on. Without it, the guard still shows your rules. |
//+------------------------------------------------------------------+
#property copyright "Trading Discipline"
#property version   "2.10"

#include <Trade\Trade.mqh>

input int InpSlippagePoints = 50;   // max slippage when closing (points)
input int InpHistoryDays    = 90;   // days of closed trades sent to the trade log
input bool InpBlockNewTrades = true; // allow closing a NEW trade when the guard has blocking switched on
input int  InpBlockSeconds   = 15;   // only a trade younger than this can be blocked

const string DIR      = "TradingDiscipline";
// One set of files per account, so several MT5 windows (several accounts)
// can run at the same time without mixing their numbers.
string Login()   { return IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)); }
string FEED()    { return "TradingDiscipline\\feed_" + Login() + ".json"; }
string COMMAND() { return "TradingDiscipline\\command_" + Login() + ".json"; }
string HISTORY() { return "TradingDiscipline\\history_" + Login() + ".json"; }

CTrade trade;
datetime lastWarn = 0;
long     blockedIds[];
int      lastDealCount = -1;
string   lastLogin = "";
datetime lastHistory = 0;

int OnInit()
  {
   Comment("");   // older versions wrote on the chart; clear it
   FolderCreate(DIR, FILE_COMMON);
   trade.SetDeviationInPoints(InpSlippagePoints);
   EventSetTimer(1);
   Tick();
   WriteHistory(true);
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason) { EventKillTimer(); Comment(""); }
void OnTimer()                  { Tick(); }
void OnTrade()                  { Tick(); WriteHistory(true); }

void Tick()
  {
   WriteFeed();
   Obey();
   if(TimeLocal() - lastHistory >= 15) WriteHistory(false);
  }

//--- money lost if price goes from `from` to the stop (0 = no stop / unknown)
double RiskMoney(const string sym, const bool buy, const double vol, const double from, const double sl)
  {
   if(sl <= 0 || vol <= 0) return 0;
   double p = 0;
   if(!OrderCalcProfit(buy ? ORDER_TYPE_BUY : ORDER_TYPE_SELL, sym, vol, from, sl, p)) return 0;
   return -p;   // positive = money at risk; negative = stop already in profit
  }

string Px(double v) { return DoubleToString(v, 6); }

string DealJson(const ulong t, const long offset)
  {
   long type = HistoryDealGetInteger(t, DEAL_TYPE);
   long entry = HistoryDealGetInteger(t, DEAL_ENTRY);
   string sym = HistoryDealGetString(t, DEAL_SYMBOL);
   double vol = HistoryDealGetDouble(t, DEAL_VOLUME);
   double price = HistoryDealGetDouble(t, DEAL_PRICE);
   double sl = HistoryDealGetDouble(t, DEAL_SL);
   bool buy = (type == DEAL_TYPE_BUY);
   long utc = (long)HistoryDealGetInteger(t, DEAL_TIME) - offset;
   double pnl = HistoryDealGetDouble(t, DEAL_PROFIT) + HistoryDealGetDouble(t, DEAL_COMMISSION)
              + HistoryDealGetDouble(t, DEAL_SWAP) + HistoryDealGetDouble(t, DEAL_FEE);
   string s = "{\"pos\":\"" + IntegerToString(HistoryDealGetInteger(t, DEAL_POSITION_ID)) + "\""
            + ",\"entry\":\"" + ((entry == DEAL_ENTRY_IN) ? "in" : "out") + "\""
            + ",\"t\":" + IntegerToString(utc) + ",\"profit\":" + Num(pnl)
            + ",\"symbol\":\"" + sym + "\",\"side\":\"" + (buy ? "buy" : "sell") + "\""
            + ",\"vol\":" + DoubleToString(vol, 2) + ",\"price\":" + Px(price) + ",\"sl\":" + Px(sl);
   if(entry == DEAL_ENTRY_IN)
      s += ",\"risk\":" + Num(RiskMoney(sym, buy, vol, price, sl));
   return s + "}";
  }

//--- the trade log: closed trades of the last InpHistoryDays days
void WriteHistory(const bool force)
  {
   lastHistory = TimeLocal();
   datetime now = TimeTradeServer();
   if(!HistorySelect(now - InpHistoryDays * 86400, now + 3600)) return;
   int total = HistoryDealsTotal();
   if(!force && total == lastDealCount && Login() == lastLogin) return;
   long offset = ServerOffset();
   string s = "{\"login\":\"" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + "\",\"deals\":[";
   bool first = true;
   for(int i = 0; i < total; i++)
     {
      ulong t = HistoryDealGetTicket(i);
      if(t == 0) continue;
      long type = HistoryDealGetInteger(t, DEAL_TYPE);
      if(type != DEAL_TYPE_BUY && type != DEAL_TYPE_SELL) continue;
      if(!first) s += ",";
      first = false;
      s += DealJson(t, offset);
     }
   s += "],\"utc\":" + IntegerToString((long)TimeGMT()) + "}";
   int h = FileOpen(HISTORY(), FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ);
   if(h == INVALID_HANDLE) return;
   FileWriteString(h, s);
   FileClose(h);
   lastDealCount = total;
   lastLogin = Login();
  }

//--- server time minus UTC, rounded to 15 minutes
long ServerOffset()
  {
   long raw = (long)(TimeTradeServer() - TimeGMT());
   return (long)MathRound(raw / 900.0) * 900;
  }

string Num(double v) { return DoubleToString(v, 2); }

void WriteFeed()
  {
   string s = "{\"login\":\"" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + "\""
            + ",\"server\":\"" + AccountInfoString(ACCOUNT_SERVER) + "\""
            + ",\"balance\":" + Num(AccountInfoDouble(ACCOUNT_BALANCE))
            + ",\"equity\":" + Num(AccountInfoDouble(ACCOUNT_EQUITY))
            + ",\"positions\":[";
   int n = PositionsTotal();
   bool firstPos = true;
   string info = "";
   for(int i = 0; i < n; i++)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      string id = IntegerToString(PositionGetInteger(POSITION_IDENTIFIER));
      string sym = PositionGetString(POSITION_SYMBOL);
      bool buy = PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY;
      double vol = PositionGetDouble(POSITION_VOLUME);
      double open = PositionGetDouble(POSITION_PRICE_OPEN);
      double sl = PositionGetDouble(POSITION_SL);
      if(!firstPos) { s += ","; info += ","; }
      firstPos = false;
      s += "\"" + id + "\"";
      info += "{\"id\":\"" + id + "\",\"symbol\":\"" + sym + "\",\"side\":\"" + (buy ? "buy" : "sell") + "\""
            + ",\"vol\":" + DoubleToString(vol, 2) + ",\"open\":" + Px(open) + ",\"sl\":" + Px(sl)
            + ",\"risk\":" + Num(RiskMoney(sym, buy, vol, open, sl)) + "}";
     }
   s += "],\"pos_info\":[" + info + "],\"deals\":[";

   long offset = ServerOffset();
   datetime now = TimeTradeServer();
   bool first = true;
   if(HistorySelect(now - 36 * 3600, now + 3600))
     {
      int total = HistoryDealsTotal();
      for(int i = 0; i < total; i++)
        {
         ulong t = HistoryDealGetTicket(i);
         if(t == 0) continue;
         long type = HistoryDealGetInteger(t, DEAL_TYPE);
         if(type != DEAL_TYPE_BUY && type != DEAL_TYPE_SELL) continue; // skip deposits etc.
         if(!first) s += ",";
         first = false;
         s += DealJson(t, offset);
        }
     }
   s += "],\"utc\":" + IntegerToString((long)TimeGMT()) + "}";

   int h = FileOpen(FEED(), FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ);
   if(h == INVALID_HANDLE) return;
   FileWriteString(h, s);
   FileClose(h);
  }

string ReadCommand()
  {
   int h = FileOpen(COMMAND(), FILE_READ | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ | FILE_SHARE_WRITE);
   if(h == INVALID_HANDLE) return "";
   string s = "";
   while(!FileIsEnding(h)) s += FileReadString(h);
   FileClose(h);
   StringReplace(s, " ", "");
   StringReplace(s, "\r", "");
   StringReplace(s, "\n", "");
   StringReplace(s, "\t", "");
   return s;
  }

long JsonLong(const string s, const string key)
  {
   int p = StringFind(s, "\"" + key + "\":");
   if(p < 0) return -1;
   return StringToInteger(StringSubstr(s, p + StringLen(key) + 3, 20));
  }

bool InList(const string s, const string key, const long id)
  {
   int p = StringFind(s, "\"" + key + "\":[");
   if(p < 0) return false;
   int from = p + StringLen(key) + 4;
   int e = StringFind(s, "]", from);
   string list = StringSubstr(s, from, e - from);
   return StringFind(list, "\"" + IntegerToString(id) + "\"") >= 0;
  }

bool AlreadyBlocked(const long id)
  {
   for(int i = 0; i < ArraySize(blockedIds); i++) if(blockedIds[i] == id) return true;
   return false;
  }

void Obey()
  {
   string cmd = ReadCommand();
   if(cmd == "") { Warn("Trading Discipline guard not found. Start it (see README)."); return; }
   long written = JsonLong(cmd, "written");
   if(written <= 0 || (long)TimeGMT() - written > 30)
     { Warn("Trading Discipline guard stopped responding. It restarts within a minute if autostart is installed."); return; }
   if(StringFind(cmd, "\"done\":true") < 0) return;
   // only for the account the guard is talking about
   if(StringFind(cmd, "\"login\":\"" + IntegerToString(AccountInfoInteger(ACCOUNT_LOGIN)) + "\"") < 0) return;
   long dayStart = JsonLong(cmd, "day_start");
   if(dayStart > 0 && (long)TimeGMT() - dayStart >= 86400) return;   // yesterday's
   bool blockOn = InpBlockNewTrades && StringFind(cmd, "\"block_on\":true") >= 0;

   // Day is done: pending orders would open new trades.
   if(blockOn)
      for(int i = OrdersTotal() - 1; i >= 0; i--)
        {
         ulong ticket = OrderGetTicket(i);
         if(ticket != 0 && trade.OrderDelete(ticket))
            Print("Trading Discipline: pending order deleted. Your day is done.");
        }
   // Only trades the guard lists AND that are brand new. Never an older trade.
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      long id = PositionGetInteger(POSITION_IDENTIFIER);
      if(!InList(cmd, "block", id) || AlreadyBlocked(id)) continue;
      long age = (long)(TimeTradeServer() - (datetime)PositionGetInteger(POSITION_TIME));
      if(age > InpBlockSeconds) continue;
      if(blockOn && !trade.PositionClose(ticket)) continue;
      int n = ArraySize(blockedIds);
      ArrayResize(blockedIds, n + 1);
      blockedIds[n] = id;
      if(blockOn)
         Alert("Trading Discipline: your day is done, so this new trade was closed. Your other trades are not touched.");
      else
         Alert("Trading Discipline: your day is done. This is a new trade after your limit. Nothing was closed. Your choice.");
     }
  }

void Warn(const string msg)
  {
   if(TimeLocal() - lastWarn < 60) return;
   lastWarn = TimeLocal();
   Print(msg);
  }
//+------------------------------------------------------------------+
