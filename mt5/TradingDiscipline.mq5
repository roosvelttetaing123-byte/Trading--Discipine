//+------------------------------------------------------------------+
//| TradingDiscipline.mq5                                            |
//| Helper for the Trading Discipline guard (blocker/guard.py).      |
//|                                                                  |
//| Every second it:                                                 |
//|  * reports balance, equity, open positions and the last 36h of   |
//|    deals to Common\Files\TradingDiscipline\feed.json             |
//|  * writes the last 90 days of deals to history.json (trade log)  |
//|  * reads the guard's command.json and obeys it:                  |
//|  (only with InpAutoClose = true; it is off by default and then  |
//|   it never closes a trade, it only shows a warning)              |
//|      locked       -> close every position, delete every order    |
//|      max_reached  -> close any position the guard didn't keep    |
//|                      (your trade over the daily max) and delete  |
//|                      pending orders                              |
//|      close        -> close these positions (no stop loss, or     |
//|                      more than your max risk at the stop)        |
//| It never opens trades. Attach it to ONE chart and leave it.      |
//| Needs "Algo Trading" switched on so it can close trades.         |
//+------------------------------------------------------------------+
#property copyright "Trading Discipline"
#property version   "1.10"

#include <Trade\Trade.mqh>

input int InpSlippagePoints = 50;   // max slippage when closing (points)
input int InpHistoryDays    = 90;   // days of closed trades sent to the trade log
input bool InpAutoClose     = false; // close trades by itself (off: it only warns, never touches a trade)

const string DIR      = "TradingDiscipline";
const string FEED     = "TradingDiscipline\\feed.json";
const string COMMAND  = "TradingDiscipline\\command.json";
const string HISTORY  = "TradingDiscipline\\history.json";

CTrade trade;
datetime lastWarn = 0;
int      lastDealCount = -1;
datetime lastHistory = 0;

int OnInit()
  {
   FolderCreate(DIR, FILE_COMMON);
   trade.SetDeviationInPoints(InpSlippagePoints);
   EventSetTimer(1);
   Tick();
   WriteHistory(true);
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason) { EventKillTimer(); }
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
   if(!force && total == lastDealCount) return;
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
   int h = FileOpen(HISTORY, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ);
   if(h == INVALID_HANDLE) return;
   FileWriteString(h, s);
   FileClose(h);
   lastDealCount = total;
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

   int h = FileOpen(FEED, FILE_WRITE | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ);
   if(h == INVALID_HANDLE) return;
   FileWriteString(h, s);
   FileClose(h);
  }

string ReadCommand()
  {
   int h = FileOpen(COMMAND, FILE_READ | FILE_TXT | FILE_ANSI | FILE_COMMON | FILE_SHARE_READ | FILE_SHARE_WRITE);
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

bool Kept(const string s, const long id) { return InList(s, "keep", id); }

//--- no stop loss, or too much at risk: the guard lists them under "close"
void CloseRuleBreakers(const string cmd)
  {
   if(!InpAutoClose)
     {
      if(StringFind(cmd, "\"close\":[\"") >= 0)
         Comment("Warning: a trade has no stop loss or risks more than your max per trade.");
      return;
     }
   if(StringFind(cmd, "\"close\":[]") >= 0 || StringFind(cmd, "\"close\":[") < 0) return;
   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      long id = PositionGetInteger(POSITION_IDENTIFIER);
      if(InList(cmd, "close", id) && trade.PositionClose(ticket))
        {
         Print("Trading Discipline closed position ", id, " (no stop loss or risk above your max per trade)");
         Comment("Trade closed: every trade needs a stop loss and may risk at most your max per trade.");
        }
     }
  }

void Obey()
  {
   string cmd = ReadCommand();
   if(cmd == "") { Warn("Trading Discipline guard not found. Start it (see README)."); return; }
   long written = JsonLong(cmd, "written");
   if(written > 0 && (long)TimeGMT() - written > 30)
      Warn("Trading Discipline guard stopped responding. It restarts within a minute if autostart is installed.");
   // A lock is obeyed even if the guard went quiet: locks never expire early.
   bool locked = StringFind(cmd, "\"locked\":true") >= 0;
   bool maxed  = StringFind(cmd, "\"max_reached\":true") >= 0;
   long dayStart = JsonLong(cmd, "day_start");
   if(dayStart > 0 && (long)TimeGMT() - dayStart >= 86400) { locked = false; maxed = false; } // yesterday's
   else if(written > 0 && (long)TimeGMT() - written <= 30) CloseRuleBreakers(cmd);   // only on a fresh command
   if(!locked && !maxed) return;
   if(!InpAutoClose)   // you asked: never close a trade automatically
     {
      Comment(locked ? "ENOUGH. Trading is locked until tomorrow. Close your trades yourself."
                     : "Daily trade limit reached. No new trades today.");
      return;
     }

   for(int i = PositionsTotal() - 1; i >= 0; i--)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      long id = PositionGetInteger(POSITION_IDENTIFIER);
      if(locked || !Kept(cmd, id))
        {
         if(trade.PositionClose(ticket))
            Print("Trading Discipline closed position ", id, locked ? " (day locked)" : " (over your daily trade limit)");
        }
     }
   for(int i = OrdersTotal() - 1; i >= 0; i--)
     {
      ulong ticket = OrderGetTicket(i);
      if(ticket != 0) trade.OrderDelete(ticket);
     }
   if(locked) Comment("ENOUGH. Trading is locked until tomorrow.");
  }

void Warn(const string msg)
  {
   if(TimeLocal() - lastWarn < 60) return;
   lastWarn = TimeLocal();
   Print(msg);
   Comment(msg);
  }
//+------------------------------------------------------------------+
