//+------------------------------------------------------------------+
//| TradingDiscipline.mq5                                            |
//| Helper for the Trading Discipline guard (blocker/guard.py).      |
//|                                                                  |
//| Every second it:                                                 |
//|  * reports balance, equity, open positions and the last 36h of   |
//|    deals to Common\Files\TradingDiscipline\feed.json             |
//|  * reads the guard's command.json and obeys it:                  |
//|      locked       -> close every position, delete every order    |
//|      max_reached  -> close any position the guard didn't keep    |
//|                      (your trade over the daily max) and delete  |
//|                      pending orders                              |
//| It never opens trades. Attach it to ONE chart and leave it.      |
//| Needs "Algo Trading" switched on so it can close trades.         |
//+------------------------------------------------------------------+
#property copyright "Trading Discipline"
#property version   "1.00"

#include <Trade\Trade.mqh>

input int InpSlippagePoints = 50;   // max slippage when closing (points)

const string DIR      = "TradingDiscipline";
const string FEED     = "TradingDiscipline\\feed.json";
const string COMMAND  = "TradingDiscipline\\command.json";

CTrade trade;
datetime lastWarn = 0;

int OnInit()
  {
   FolderCreate(DIR, FILE_COMMON);
   trade.SetDeviationInPoints(InpSlippagePoints);
   EventSetTimer(1);
   Tick();
   return(INIT_SUCCEEDED);
  }

void OnDeinit(const int reason) { EventKillTimer(); }
void OnTimer()                  { Tick(); }
void OnTrade()                  { Tick(); }

void Tick()
  {
   WriteFeed();
   Obey();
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
   for(int i = 0; i < n; i++)
     {
      ulong ticket = PositionGetTicket(i);
      if(ticket == 0) continue;
      if(!firstPos) s += ",";
      firstPos = false;
      s += "\"" + IntegerToString(PositionGetInteger(POSITION_IDENTIFIER)) + "\"";
     }
   s += "],\"deals\":[";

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
         long entry = HistoryDealGetInteger(t, DEAL_ENTRY);
         string e = (entry == DEAL_ENTRY_IN) ? "in" : "out";
         long utc = (long)HistoryDealGetInteger(t, DEAL_TIME) - offset;
         double pnl = HistoryDealGetDouble(t, DEAL_PROFIT) + HistoryDealGetDouble(t, DEAL_COMMISSION)
                    + HistoryDealGetDouble(t, DEAL_SWAP) + HistoryDealGetDouble(t, DEAL_FEE);
         if(!first) s += ",";
         first = false;
         s += "{\"pos\":\"" + IntegerToString(HistoryDealGetInteger(t, DEAL_POSITION_ID)) + "\""
            + ",\"entry\":\"" + e + "\",\"t\":" + IntegerToString(utc) + ",\"profit\":" + Num(pnl) + "}";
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

bool Kept(const string s, const long id)
  {
   int p = StringFind(s, "\"keep\":[");
   if(p < 0) return false;
   int e = StringFind(s, "]", p);
   string list = StringSubstr(s, p + 8, e - p - 8);
   return StringFind(list, "\"" + IntegerToString(id) + "\"") >= 0;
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
   if(!locked && !maxed) { if(lastWarn == 0) Comment(""); return; }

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
