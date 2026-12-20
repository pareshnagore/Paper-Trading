import 'dart:async';

import 'package:flutter/material.dart';

import 'api.dart';
import 'chart_page.dart';
import 'format.dart';
import 'order_sheet.dart';
import 'theme.dart';

/// Watchlist names are fixed for v1. They must match the backend's WATCHLIST_NAMES.
const kWatchNames = ['Momentum', 'Value', 'Swing', 'Volume'];

/// The watchlist the owner was last looking at, kept for the life of the app process.
///
/// Leaving the screen and coming back restores it; closing the app starts again at the first
/// list. Deliberately in memory only: no stored preference, so a cold start is always predictable.
int kLastWatchIndex = 0;

/// Auto-refresh interval for prices while the watchlist is on screen. Upstox LTP is pulled, so
/// 5 s keeps the phone's load and the API calls modest.
const kQuoteRefresh = Duration(seconds: 5);

/// Watchlist: one tab per portfolio, one card per symbol with LTP and change. Tap a card to
/// trade. Long-press and drag the handle to reorder; long-press text removes a symbol.
class WatchlistPage extends StatefulWidget {
  const WatchlistPage({super.key, required this.api});
  final Api api;

  @override
  State<WatchlistPage> createState() => _WatchlistPageState();
}

class _WatchlistPageState extends State<WatchlistPage> with SingleTickerProviderStateMixin {
  late final TabController _tabs = TabController(
      length: kWatchNames.length, vsync: this,
      initialIndex: kLastWatchIndex.clamp(0, kWatchNames.length - 1));
  final Map<String, List<Map<String, dynamic>>> _quotes = {};
  final Map<String, String?> _errors = {};
  DateTime? _asOf;
  Timer? _timer;
  bool _reordering = false;

  @override
  void initState() {
    super.initState();
    _tabs.addListener(() {
      kLastWatchIndex = _tabs.index;          // remembered across screens, not across a restart
      if (!_tabs.indexIsChanging) _refresh();
    });
    _refresh();
    _timer = Timer.periodic(kQuoteRefresh, (_) => _refresh());
  }

  @override
  void dispose() {
    _timer?.cancel();
    _tabs.dispose();
    super.dispose();
  }

  String get _current => kWatchNames[_tabs.index];

  Future<void> _refresh() async {
    if (_reordering) return; // do not reshuffle the list while the user is dragging
    final name = _current;
    try {
      final res = await widget.api.watchlistQuotes(name);
      _quotes[name] = [for (final q in res['quotes'] as List) Map<String, dynamic>.from(q as Map)];
      _errors[name] = null;
      _asOf = _latestTrade(_quotes[name]!);
    } on ApiException catch (e) {
      _errors[name] = e.message;
    }
    if (mounted) setState(() {});
  }

  Future<void> _openTrade(String symbol, {String side = 'BUY'}) async {
    await Navigator.of(context).push(MaterialPageRoute(
        fullscreenDialog: true,
        builder: (_) => OrderSheet(
              api: widget.api,
              symbol: symbol,
              initialSide: side,
              portfolio: _current,
            )));
    _refresh();
  }

  /// The chart opens from the symbol itself: a tap on the row stays a no-op so the trade sheet
  /// is only ever opened deliberately, from B or S.
  Future<void> _openChart(String symbol, String instrumentKey) async {
    await Navigator.of(context).push(MaterialPageRoute(
        builder: (_) => ChartPage(
              api: widget.api,
              instrumentKey: instrumentKey,
              symbol: symbol,
            )));
  }

  Future<void> _addSymbol() async {
    final sym = await showDialog<String>(
      context: context,
      builder: (ctx) => _SymbolSearchDialog(api: widget.api, listName: _current),
    );
    if (sym == null || sym.isEmpty) return;
    try {
      await widget.api.addWatchItem(_current, sym);
      await _refresh();
    } on ApiException catch (e) {
      _toast(e.message);
    }
  }

  Future<void> _remove(String sym) async {
    try {
      await widget.api.removeWatchItem(_current, sym);
      await _refresh();
    } on ApiException catch (e) {
      _toast(e.message);
    }
  }

  /// Persists the new order to the backend. On failure the list reloads from the server.
  Future<void> _onReorder(int oldIndex, int newIndex) async {
    final rows = List<Map<String, dynamic>>.from(_quotes[_current] ?? const []);
    final moved = rows.removeAt(oldIndex);
    rows.insert(newIndex, moved);
    setState(() => _quotes[_current] = rows);
    try {
      await widget.api.reorderWatchlist(
          _current, [for (final r in rows) r['symbol'] as String]);
    } on ApiException catch (e) {
      _toast(e.message);
      _reordering = false;
      await _refresh();
    }
  }

  void _toast(String msg) {
    if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
  }

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final rows = _quotes[_current] ?? const [];
    final err = _errors[_current];
    final color = Brand.portfolio(_current);

    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(12, 4, 4, 0),
          child: Row(children: [
            Expanded(
              child: TabBar(
                controller: _tabs,
                isScrollable: false,
                indicatorColor: color,
                labelColor: scheme.onSurface,
                // Four names share the row with two icon buttons, so the labels are set small
                // enough to fit whole: "Momentum" was being clipped to "Mom".
                labelPadding: EdgeInsets.zero,
                labelStyle: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
                unselectedLabelStyle: const TextStyle(fontSize: 12),
                tabs: [for (final n in kWatchNames) Tab(text: n)],
              ),
            ),
            // Compact icon buttons: at their default 48 dp each they took a fifth of the row and
            // squeezed the four names. Sitting them tight together hands that width to the tabs.
            IconButton(
              icon: Icon(_reordering ? Icons.check : Icons.swap_vert),
              iconSize: 20,
              visualDensity: VisualDensity.compact,
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 32, minHeight: 40),
              tooltip: _reordering ? 'Done reordering' : 'Reorder',
              onPressed: rows.length < 2
                  ? null
                  : () => setState(() => _reordering = !_reordering),
            ),
            IconButton(
              icon: const Icon(Icons.add),
              iconSize: 20,
              visualDensity: VisualDensity.compact,
              padding: EdgeInsets.zero,
              constraints: const BoxConstraints(minWidth: 32, minHeight: 40),
              tooltip: 'Add symbol',
              onPressed: _addSymbol,
            ),
          ]),
        ),
        Expanded(
          child: RefreshIndicator(
            onRefresh: _refresh,
            child: rows.isEmpty
                ? ListView(children: [
                    if (err != null)
                      Padding(
                        padding: const EdgeInsets.all(16),
                        child: Text(err, style: TextStyle(color: scheme.error)),
                      ),
                    Padding(
                      padding: const EdgeInsets.all(32),
                      child: Column(children: [
                        Icon(Icons.visibility_outlined, size: 40, color: scheme.outline),
                        const SizedBox(height: 8),
                        Text('$_current is empty.', textAlign: TextAlign.center),
                        const SizedBox(height: 4),
                        Text('Tap + to add a symbol.',
                            style: TextStyle(color: scheme.onSurfaceVariant)),
                      ]),
                    ),
                  ])
                : ReorderableListView.builder(
                    padding: const EdgeInsets.fromLTRB(12, 8, 12, 16),
                    buildDefaultDragHandles: false,
                    itemCount: rows.length,
                    onReorderStart: (_) => setState(() => _reordering = true),
                    onReorderEnd: (_) => setState(() => _reordering = false),
                    onReorderItem: _onReorder,
                    itemBuilder: (_, i) {
                      final r = rows[i];
                      final sym = r['symbol'] as String;
                      return _SymbolCard(
                        key: ValueKey('$_current:$sym'),
                        index: i,
                        row: r,
                        accent: color,
                        reordering: _reordering,
                        onChart: () => _openChart(sym, r['instrument_key'] as String),
                        onBuy: () => _openTrade(sym, side: 'BUY'),
                        onSell: () => _openTrade(sym, side: 'SELL'),
                        onRemove: () => _remove(sym),
                      );
                    },
                  ),
          ),
        ),
        if (_asOf != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Text(
              'As of ${_fmtTrade(_asOf!)}'
              '${_reordering ? ' · drag to reorder' : ''}',
              style: Theme.of(context).textTheme.bodySmall,
            ),
          ),
      ],
    );
  }
}

/// Newest trade time across the rows: the age of the prices on screen.
DateTime? _latestTrade(List<Map<String, dynamic>> rows) {
  int? best;
  for (final r in rows) {
    final ms = r['price_trade_ms'];
    if (ms is int && (best == null || ms > best)) best = ms;
  }
  return best == null ? null : DateTime.fromMillisecondsSinceEpoch(best);
}

String _fmtTrade(DateTime t) {
  const days = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
  final l = t.toLocal();
  final hh = l.hour.toString().padLeft(2, '0');
  final mm = l.minute.toString().padLeft(2, '0');
  return '${days[l.weekday - 1]} ${l.day} ${months[l.month - 1]}, $hh:$mm';
}

class _SymbolCard extends StatelessWidget {
  const _SymbolCard({
    super.key,
    required this.index,
    required this.row,
    required this.accent,
    required this.reordering,
    required this.onChart,
    required this.onBuy,
    required this.onSell,
    required this.onRemove,
  });

  final int index;
  final Map<String, dynamic> row;
  final Color accent;
  final bool reordering;
  final VoidCallback onChart;
  final VoidCallback onBuy;
  final VoidCallback onSell;
  final VoidCallback onRemove;

  @override
  Widget build(BuildContext context) {
    final scheme = Theme.of(context).colorScheme;
    final tt = Theme.of(context).textTheme;
    final sym = row['symbol'] as String;
    final ltp = price(row['ltp'] as String?);
    final chg = row['change'] as String?;
    final pct = row['change_pct'] as String?;
    final showChange = _hasChange(chg, pct);
    final up = (double.tryParse(chg ?? '') ?? 0) >= 0;
    final changeColor = !showChange
        ? scheme.onSurfaceVariant
        : (up ? Brand.buy : Brand.sell);

    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onLongPress: reordering ? null : onRemove,
        child: IntrinsicHeight(
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Container(width: 4, color: accent),
              Expanded(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(14, 12, 8, 12),
                  child: Row(children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          InkWell(
                            onTap: reordering ? null : onChart,
                            borderRadius: BorderRadius.circular(6),
                            child: Padding(
                              padding: const EdgeInsets.symmetric(vertical: 2, horizontal: 2),
                              child: Row(mainAxisSize: MainAxisSize.min, children: [
                                Text(sym,
                                    style: tt.titleMedium
                                        ?.copyWith(fontWeight: FontWeight.w700)),
                                const SizedBox(width: 4),
                                Icon(Icons.show_chart, size: 14, color: scheme.outline),
                              ]),
                            ),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            'NSE · equity',
                            style: tt.bodySmall?.copyWith(color: scheme.onSurfaceVariant),
                          ),
                        ],
                      ),
                    ),
                    Column(
                      crossAxisAlignment: CrossAxisAlignment.end,
                      children: [
                        Text('₹$ltp',
                            style: tt.titleMedium?.copyWith(
                                fontWeight: FontWeight.w700,
                                fontFeatures: const [FontFeature.tabularFigures()])),
                        if (showChange)
                          Text('${_signed(chg)} (${pct ?? ''}%)',
                              style: TextStyle(
                                  color: changeColor,
                                  fontSize: 12,
                                  fontWeight: FontWeight.w600,
                                  fontFeatures: const [FontFeature.tabularFigures()])),
                      ],
                    ),
                    const SizedBox(width: 8),
                    if (reordering)
                      ReorderableDragStartListener(
                        index: index,
                        child: Icon(Icons.drag_indicator, color: scheme.outline),
                      )
                    else
                      Row(mainAxisSize: MainAxisSize.min, children: [
                        _TradeButton(label: 'B', color: Brand.buy, onTap: onBuy),
                        const SizedBox(width: 6),
                        _TradeButton(label: 'S', color: Brand.sell, onTap: onSell),
                      ]),
                  ]),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _TradeButton extends StatelessWidget {
  const _TradeButton({required this.label, required this.color, required this.onTap});
  final String label;
  final Color color;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      borderRadius: BorderRadius.circular(8),
      child: Container(
        width: 32,
        height: 32,
        alignment: Alignment.center,
        decoration: BoxDecoration(
          color: color.withValues(alpha: 0.14),
          borderRadius: BorderRadius.circular(8),
        ),
        child: Text(label, style: TextStyle(color: color, fontWeight: FontWeight.w800)),
      ),
    );
  }
}


/// Change is shown only when the backend returned both figures. Missing is hidden, never 0.
bool _hasChange(String? chg, String? pct) =>
    chg != null && double.tryParse(chg) != null && pct != null && double.tryParse(pct) != null;

String _signed(String? v) {
  final d = v == null ? null : double.tryParse(v);
  if (d == null) return '—';
  return '${d >= 0 ? '+' : ''}${d.toStringAsFixed(2)}';
}


/// Type-ahead for the add-symbol box: the first few matching NSE symbols, tap one to add it.
class _SymbolSearchDialog extends StatefulWidget {
  const _SymbolSearchDialog({required this.api, required this.listName});
  final Api api;
  final String listName;

  @override
  State<_SymbolSearchDialog> createState() => _SymbolSearchDialogState();
}

class _SymbolSearchDialogState extends State<_SymbolSearchDialog> {
  final _controller = TextEditingController();
  Timer? _debounce;
  List<Map<String, dynamic>> _hits = [];
  bool _busy = false;

  @override
  void dispose() {
    _debounce?.cancel();
    _controller.dispose();
    super.dispose();
  }

  void _onChanged(String value) {
    _debounce?.cancel();
    setState(() {});                       // the Add button and the hint follow the typing
    final q = value.trim();
    if (q.length < 2) {
      _hits = [];
      return;
    }
    _debounce = Timer(const Duration(milliseconds: 250), () => _search(q));
  }

  Future<void> _search(String q) async {
    setState(() => _busy = true);
    try {
      final hits = await widget.api.searchInstruments(q);
      // Ignore a reply that arrived after the box moved on.
      if (mounted && _controller.text.trim() == q) setState(() => _hits = hits);
    } on ApiException {
      if (mounted) setState(() => _hits = []);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final typed = _controller.text.trim().toUpperCase();
    return AlertDialog(
      title: Text('Add to ${widget.listName}'),
      content: SizedBox(
        width: 380,
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            TextField(
              controller: _controller,
              autofocus: true,
              textCapitalization: TextCapitalization.characters,
              decoration: const InputDecoration(labelText: 'Symbol or company name'),
              onChanged: _onChanged,
              onSubmitted: (v) => Navigator.pop(context, v.trim().toUpperCase()),
            ),
            if (_busy)
              const Padding(
                padding: EdgeInsets.only(top: 8),
                child: LinearProgressIndicator(minHeight: 2),
              ),
            // The keyboard eats most of the dialog's height, so the suggestions scroll while the
            // box above them stays put.
            Flexible(
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    for (final h in _hits)
                      ListTile(
                        dense: true,
                        contentPadding: EdgeInsets.zero,
                        title: Row(children: [
                          Text('${h['symbol']}'),
                          // Trade-for-trade: the exchange allows delivery only, so a same-day exit
                          // is not possible. Worth saying before it is added, not after.
                          if (h['t2t'] == true)
                            Padding(
                              padding: const EdgeInsets.only(left: 6),
                              child: Text('T2T',
                                  style: TextStyle(
                                      fontSize: 10,
                                      fontWeight: FontWeight.w700,
                                      letterSpacing: 0.5,
                                      color: Theme.of(context).colorScheme.error)),
                            ),
                        ]),
                        subtitle: Text('${h['name'] ?? ''}',
                            maxLines: 1, overflow: TextOverflow.ellipsis),
                        onTap: () => Navigator.pop(context, h['symbol'] as String),
                      ),
                    if (!_busy && typed.length >= 2 && _hits.isEmpty)
                      const Padding(
                        padding: EdgeInsets.only(top: 8),
                        child: Text('No NSE equity matches.', style: TextStyle(fontSize: 12)),
                      ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(context), child: const Text('Cancel')),
        FilledButton(
          onPressed: typed.isEmpty ? null : () => Navigator.pop(context, typed),
          child: const Text('Add'),
        ),
      ],
    );
  }
}
