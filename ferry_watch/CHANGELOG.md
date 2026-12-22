# Changelog

## 0.85.17

- **Old wind looks old.** While the Finnish Meteorological Institute doesn't answer, the
  weather stations keep their last readings on the map, and those looked just like fresh
  ones, however old. A reading more than two hours old is now drawn pale with a dark figure,
  until a new one comes.

## 0.85.16

- **One broken station no longer stops the rest.** A single Swedish station whose file gave an
  error kept every station after it, and all of Norway's, from getting the latest snow and
  weather, and held up the collecting of everyone's history. It is now passed over, with a
  line in the log, and asked again six hours later. When a whole service is down, the others
  still get theirs.
- **Wave buoys stay on the map.** When the Finnish Meteorological Institute answered for the
  wind but not for the waves or the sea temperature, the buoys vanished for ten minutes and
  their graphs were empty for an hour. The last reading now stays, for as long as it would
  have shown anyway, and it is asked for again after two minutes. An answer without any
  readings at all no longer empties the map of weather stations.
- **The scanned charts stay.** When Traficom's list of them couldn't be read at the weekly
  look, they were gone until a restart. The last good list now stays, and it is asked for
  again within the hour.
- **Building ages come back.** A square whose ages couldn't be fetched stayed empty for a day.

## 0.85.15

- **Ships move again as soon as you unlock the phone.** A phone that slept, or went from
  Wi-Fi to mobile data, can keep a dead connection for many minutes without noticing. The
  ships then stood still while the panel said "Live". After more than a minute's sleep the
  connection is now made anew, and while the panel is open the app is asked every half a
  minute whether it is still there.
- **The map fills in by itself.** Whatever was asked for while the app restarted, the phone
  had no network or Home Assistant's sign-in had run out used to stay missing until you moved
  the map away and back: squares of the chart, the old photos and the satellite pictures, and
  a whole weather, snow or satellite layer if you switched it on in that moment. All of it is
  now asked for again after a few seconds, and at once when the app is back.

## 0.85.14

- **Newer picture library.** Pillow, which opens and draws the map pictures, goes from 12.3.0
  to 13.0.0, which closes 42 known security holes. Every map square drawn with both came out
  the same to the last pixel. Pictures from the map services are now opened only as the four
  kinds they send, so the library's readers for forty other kinds, where most of the holes
  were, never see them. That also saves 5 MB of memory the first time a service answers with
  an error text in place of a picture.
- **The Land Survey key stays out of sight.** When the Land Survey's aerial photos or property
  ids failed, the error shown in Settings had the whole address in it, key included, and for
  the property ids the log had it too. It now says `api-key=***`, and so does every line of
  the log.

## 0.85.13

- **Backups with whole databases.** Home Assistant copies the app's data while the app goes on
  writing, and a database copied half way through a change can come back damaged. In a test at
  the app's usual pace that happened to about one copy in ten. The app now leaves its databases
  alone while a backup is made (new ship positions wait beside them for that time).
  The log shows it: "Backup: keeping the databases still", then "Backup: done after 12 s".

## 0.85.12

- **Map squares survive a hard stop.** When the NAS or the Home Assistant machine goes down
  without a shutdown, the files written in the last half a minute keep their names but lose
  their contents. The app took such an empty file for "the service has nothing here", so
  those squares of the chart, the satellite pictures and the sea marks stayed blank for up to
  a month, and those of the old photos for good. An empty file is now asked for again.
  Squares that really have nothing are marked as such from now on; the ones kept from before
  aren't, so they are asked for once more when you look at them.
- **Stations get their history back.** A snow or weather station that was being collected at
  such a moment counted as done with an empty file, and only filled up from that day on. At
  the first start all stations are looked through, and a lost history is collected again in
  the background (Finland's takes some hours, latest days first).
- A forecast that lost one of its hours that way is fetched again, where the temperature,
  wind and wave layers showed nothing until the next forecast.
- A ship photo of your own is safely on the disk before the app says it is saved.

## 0.85.11

- **Inner-route alerts wait out a Home Assistant restart.** An alert was tried for about a
  minute and then dropped, so a ferry that took the inner route while Home Assistant
  restarted or updated went unannounced. It is now tried again every half a minute for as
  long as the passage is fresh (10 minutes), also while Home Assistant is still starting
  and doesn't know the phone yet, and across a restart of Ferry Watch itself. The minutes
  until the ship passes you count from the passage, so a late alert has them right.
- **A line crossed while Ferry Watch restarts still counts.** After an update the app knew
  nothing of where the ships had just been, so a ferry that crossed the line in that
  minute gave no alert and was missing from the stats.
- **Live ships start at once.** At a start the app first looked up every followed ship (15
  seconds or more with the fleets on) before it listened to the live positions, and one
  odd answer in between, such as a maintenance page, left it without live ships or alerts
  until the next restart, with nothing in the log. It now listens first, and an odd answer
  costs only that ship's look-up.
- **Background jobs go on after an error.** Aircraft, port calls, the Home Assistant
  sensors, the clearing of old map pieces and others each stopped for good at the first
  error nobody had thought of. They now say so in the log and start again, and each part
  of the clearing up runs on its own.
- A ship report dated in the future (a wrong clock at a shore station) no longer holds the
  ship still on the map until that time comes.

## 0.85.10

- **The snow layer keeps up with a pan.** The snow was one picture the size of the screen,
  drawn again only once the finger let go (about a quarter of a second a picture on a
  phone-speed processor), so a pan showed bare map with a straight edge until the snow
  popped in. It is now drawn 300 px past each side of the screen, so a pan brings in snow
  (and badges) already there, and it is drawn again only when the view nears its edge or
  settles well off its middle. The snow worked out so far is kept for the next picture,
  which works out only the part a pan brought in; from zoom 8 in, the spread between the
  stations is worked out on a grid of about 3.4 km instead of every 6 px, which looks the
  same and is quicker. A short pan now costs about a tenth of the work it did, a long one
  a little over half, and the same day drawn again (a weather station moved) almost
  nothing. Taps on badges and on the field work wherever the map has moved since.

## 0.85.9

- **A tap on the snow field tells the depth there.** Away from the stations a tap used to
  give nothing. It now says how much snow there is about there (worked out from the
  stations around, as the colours are), or "No snow here", with the nearest station's
  reading, its distance and a link to open its winters. With *Against the usual* on, it
  says how much more or less snow there is than usual. A tap right on a station still
  opens its winters.
- **The chart without a grid.** On screens with a fractional scale (many phones, and
  Windows at 125 or 150 %) the drawn chart, the sharpened old photos and the sea's
  pictures showed a faint line at every tile edge across the white sea. The tiles now
  meet without one.
- **Historic images:** the *Compare with* list keeps the capitals in place names ("1917–1918
  map of Helsinki", "Estonian topographic map"), and *Enhance*, which only works on aerial
  photos, is hidden while old maps are shown.
- **Smaller things:** *Wind* sits next to *Wind gusts* in the weather sheet (it was last);
  the colour legend and the tap box blur what lies under them, so ship names don't read
  through; a ship that has just reported says "Last report just now" (not "0 s ago"), and
  "2 h ago" drops its "0 min".

## 0.85.8

- **New: Forecast here.** A large chart of the next 48 hours at any one place: from a long
  press's *What's here* (**48 h forecast**), from the values a tap on the map shows while
  a weather layer is on, or from a weather station's card. Temperature, wind with gusts
  and direction, rain or snow, cloud at three heights and, by the sea, the waves, hour by
  hour with the night shaded. It is FMI's forecast for that very spot (2.5 km), not the
  colour layers' points 30 km apart. Before "Now", the nearest weather station's last 24
  hours run into it, so you can see how well the model is doing today. Over it: this
  hour, the next day's low and high, the strongest gust, the rain to come and the highest
  waves.

## 0.85.7

- **Weather layers show at once.** Opening the panel a few hours later, the temperature,
  wind, rain, clouds, waves and snow layers used to wait for FMI's new forecast (a few
  seconds) before drawing anything. They now draw the last forecast straight away and
  switch to the new one as soon as it has come, without a reload. A forecast more than
  half a day past its time is still waited for, as before.
- **A layer switched on while the panel was still starting** could stay empty for up to
  half an hour (its times weren't asked for). It now shows as soon as they come.
- **Ship card times say the day when it isn't today.** "In port in Helsinki since 10:12"
  for a ship that has been there since last Tuesday now reads "since Tue 8 Dec, 10:12",
  and so do the port times and the AIS ETA. Port names from AIS no longer shout
  ("STOCKHOLM" is "Stockholm"), and a ship lying in port no longer shows a speed scale
  with "Top 0.0 kn".

## 0.85.6

- **The chosen ship is drawn over the weather stations.** A station's wind disc next to
  the fairway could hide the ship whose card was open; the chosen ship now sits on top
  (the others still sit under the stations, so those stay easy to tap).
- The weather scale's numbers no longer run into each other ("-20-10" on the temperature
  scale), and the day names under the weather timeline keep apart on a phone instead of
  overlapping ("Fri 18Sat 19").

## 0.85.5

- **Smoother panning with the snow or wind layer on.** A layer that takes a while to draw
  isn't drawn again in the middle of a drag, when it made the whole map stutter. It now
  catches up as soon as the finger pauses or lets go. Layers that draw quickly still
  follow along as you drag. In a test drag with the snow layer, the stuttering frames
  went from 142 to 15.
- **The ship stays in sight when its card opens up** on a phone. Dragging the card up or
  tapping ⌄ used to cover the ship; the map now moves it into the part above the card.
- The snow view's station picker says "since 1970" for a station still measuring, instead
  of "1970–2027".

## 0.85.4

- **Waves and wind, large, up to 30 days back.** On a station card, the Waves, Sea and Wind
  boxes (marked ›) now open a full-screen view of the past 24 hours, 7 days or 30 days,
  hour by hour. The readings come from FMI when the view opens, since FMI keeps them for
  years, so nothing more is stored on the NAS. A buoy's waves have the wind and gusts of
  the nearest wind station drawn over them, on their own scale at the right. Below them
  the wind's direction is shown hour by hour, then the sea temperature. You can turn each
  line on or off, or take the wind from another of the three nearest stations. A wind
  station's view has the nearest buoy's waves under its wind.
- Above the graph: the highest waves with the wind at that hour, the average, the
  strongest gust and how much the sea has warmed or cooled. Under it, when the waves
  clearly follow the wind, how many hours behind they build (from how the two lines go
  together over the span). A finger or the mouse on the graph reads out every value at that
  hour, and ⤢ opens it sideways full screen like every other graph.

## 0.85.3

- **Weather stations no longer vanish after zooming out and back in.** Zoomed out, stations
  too close together give way to their neighbours; those never came back when zooming in
  again, so the coast's stations (and the snow depths shown on their markers, Helsinki
  Kaisaniemi and Espoo Tapiola among them) were gone until the page was reloaded. This was
  also why a station could disappear after tapping others: it could still be tapped but
  not seen.
- **The snow layer opens faster.** The usual depth for each day, which each station's
  reading is held against, was worked out again for every station whenever that day's
  readings came in, which took the map 5–10 s on the NAS. It only depends on past winters,
  so it is now worked out once a winter (or when older history comes in) and kept on disk
  between restarts.

## 0.85.2

- **Snow records reach further back where a station has moved.** When an FMI snow station
  started recently (Espoo Tapiola from 2013, for example) and a closed FMI station within
  10 km measured snow for at least a year earlier, the older winters are carried into its
  history and charts. Its own readings always win; the borrowed winters only fill the years
  before it started. Under the station name a line says where its own readings start and
  which closed station the older winters come from, how far away, and for which years, with
  a link to that station's own record. FMI's open daily snow data starts in 1959.

## 0.85.1

- **Graphs show their values under a finger or the mouse**, the same way everywhere: a line
  down the graph and a small box with the time and values at that point. New on the station
  card's 24 hours (wind and gusts, waves, sea) and week (each hour's temperature with the
  day's snow and rain), the logbook's speed and depth profile, the stats bars on a phone,
  and the passages-by-day squares on a phone. In the large view every graph reads out in a
  bar above it as the finger moves, the snow and climate charts, stripes and bars included.
  A finger moving sideways on a graph reads it; up and down still scrolls the page.

## 0.85.0

- **Every graph opens large, the same way everywhere.** A small ⤢ button in the corner of
  each graph (the station card's 24 hours and week, the snow and climate views' charts,
  stripes, bars and maps, the stats and the logbook) opens it full screen, with its heading
  and description above it. On a phone held upright a wide graph turns sideways to use the
  whole screen (⟳ turns it back); pinch or double-tap zooms, a drag moves it, and ✕, Esc or
  the phone's back button closes it. The graphs keep their own taps (a winter to compare, a
  bar's details).

## 0.84.9

- **One station card for every station.** A weather station, wave buoy, snow post or climate
  station now opens the same card: boxes for the wind (or waves), the temperature now, snow,
  rain and the sea, where there are any; under them two tabs, the past 24 hours of the wind
  (or waves) and the week of temperature, snow and rain. A box marked › opens its big view
  (snow history, climate history); the wind's and waves' boxes show their 24 hours. The card
  remembers the tab chosen last. Weather stations get their week from their own (or the nearest)
  thermometer, so their temperature history is there too.
- The card keeps clear of the map's buttons on the right when it pans into view.

## 0.84.8

- **A tidier phone layout at the bottom of the map.** The weather legend keeps its heading on
  one line, drops the "tap a station" tip and is narrower, so it no longer runs under the
  scale bar; the scale bar is smaller; the snow legend says "All readings from today" (or
  "Readings: Finland 9 Dec · …") instead of a long line; and the pill that brings the
  player back sits above the map credits instead of on them.

## 0.84.7

- **Snow: 0 cm days that most likely mean "not measured" are filled in.** Some records
  (MET Norway's older years, e.g. Storstilla) have 0 on every day between readings a week
  apart, so deep white readings had bare ground between them and the snow-days trend came
  out impossible (+48 days a decade). A run of 0s between two snowy readings at most 31 days
  apart now counts as unmeasured when the snow before couldn't have melted that fast (over
  10 cm a day) and either it was deep (30 cm+) or the winter has three or more such dips.
  A slow melt, or one shallow dip, still counts as bare. Norwegian stations only: FMI and
  SMHI mark "not measured" apart from bare ground.

## 0.84.6

- **Fixed: weather stations with a snow station on the same spot could vanish** (around
  Helsinki and Espoo) when the snow layer was on: giving them the snow tag redrew too small
  a patch of the map, which wiped the marker instead. They now show, with the tag.
- **Fixed: the station card's hourly temperature line didn't show.** FMI answers at most a
  week per request, and the card asked for eight days at once, so it fell back to the band.
  It now asks in two parts.
- **A double tap and slide to zoom no longer leaves a ship's or station's card open**: the
  first tap of the two opened it before the second came; it now closes when the zoom starts.
- **Snow, climate and weather layers now draw while you pan**, a few times a second, instead
  of leaving the newly shown part empty until the finger lets go.

## 0.84.5

- **The station card's week is an hourly temperature line** where FMI measures the
  temperature (Finnish stations): each night's low and afternoon's high show, and today
  runs up to now, ending in a dot with the latest value. The middle box shows the
  temperature now and today's low so far. FMI's daily low and high only come the day
  after, so the old band always stopped at yesterday. Swedish and Norwegian stations, and
  past weeks picked on the time bar, keep the daily low-to-high band.

## 0.84.4

- **One marker where a snow station and a weather station share a spot.** The snow
  layer's badge no longer sits under the wind disc: the wind disc stays, with a small tag
  on its lower right corner, a snowflake and the snow depth in the snow layer's colours
  (dashed when the reading is from an earlier day). A tap still opens the station card
  with both the snow and the weather now.

## 0.84.3

- **The snow, climate and weather fields follow a pinch zoom.** They used to stay put
  while two fingers zoomed the map and only jumped into place on letting go; now they
  grow and shrink with the map, and are drawn sharp again when the fingers lift.

## 0.84.2

- **Slower time-lapse in the history panel.** The speed is now a list to pick from, and
  goes down to 1 min a second for the last 24 hours (also 5 and 15 min a second), as well
  as the faster ones as before. It still starts at the usual speed.
- Fixed an error at start-up (from 0.84.1's wrecks on the other maps) that showed in the
  browser console when the panel opened.

## 0.84.1

- **The old pictures of the whole capital region are kept in the background**, not just
  Kirkkonummi's: every service's photos and maps from before 2000 over Kirkkonummi with
  Porkkala, Espoo, Helsinki, Vantaa and Sipoo, the Land Survey's old maps included. The
  modern years are left out (they're easy to get again), so the space goes to the old
  ones. It goes as deep as fits in the Space setting, up to zoom 18, and further by itself
  when the space grows. The Historic panel's save line says the zoom it's at, and how
  much space the sharpest would need.
- **Northern lights alert.** Every 15 minutes the Northern lights layer's nowcast (NOAA's
  aurora chance, the darkness and the clouds) is read where your phone last was. At a 50%
  or better chance of seeing them, one notification goes to the phone ("Northern lights:
  62% chance of seeing them where you are now (clear sky)"), and an open panel shows the
  same note. At most one a night, unless the chance later climbs 20 points higher; none
  after 21:00. On/off, the level (50 to 80%) and the last hour are under Settings, Alerts.
  The phone isn't asked for a new position for this: its last known one is used.
- **Ships no longer cover the weather stations.** The wind circles, wave and sea
  temperature tags are drawn over the ships now. A ship under a station can still be
  tapped where it shows; a tap on the station itself opens the station.
- **The Gulf of Finland wave buoy is back.** Zoomed out, a station closer than a marker's
  width to a windier one gave way to it, and the buoys (with no wind) always lost: the
  Gulf of Finland buoy hid behind the coastal station north of it. The wave buoys now come
  first, and a coastal station next to one gives way instead.
- **Wave buoys and sea stations show their past 24 hours.** Tapping a buoy shows its wave
  height over the past day (with the day's top); a sea station without waves shows its
  water temperature. Wind stations keep their wind and gust graph.
- **Weather station cards look like the snow and climate cards.** The latest values in
  boxes (wind and its direction, waves, air, sea), then the past 24 hours on a graph with
  its scale at the left, the first, highest and latest values written on it, the hours
  under it and "Now" at the right.
- **Wrecks and heritage sites on the other maps, close in.** On the Map, Satellite, Recent
  and Terrain views (and the raster chart), Museovirasto's wrecks, underwater sites and
  coastal defence sites show from zoom 15 as small magenta marks without names: a ring with
  a dot for a wreck, a ring for another underwater site, a square for a defence site. A
  tap gives the same card as on the drawn chart, which stays where they show in full. The
  "Wrecks and coastal heritage" switch turns them off everywhere.
- **Tapping a ship's track shows its speed and time there, not the weather.** A tap
  within a finger's width of the track counts as a tap on it; before, a tap just beside
  the thin line opened the weather layer's value box ("No ice") instead.
- **The drawn chart's OpenStreetMap data no longer waits on one busy server.** Cables,
  pipelines, nature reserves and the coasts outside Finland come from OpenStreetMap's
  Overpass servers. The main one is often full ("at capacity"), and the chart only ever
  asked it, so a block's cables or reserves were often left out until a later try. It now
  moves on to the three other servers the harbours already use, starting with the one that
  answered last, and the log says "OpenStreetMap's servers are busy" instead of the
  server's whole message.
- **The rain radar plays back smoothly.** Each new frame now fades in over the one before,
  which only goes once the new one is fully shown. Before, the old frame was taken away
  at once while the new one was still fading in, so the rain blinked between frames.
- **The rain radar plays back with fewer waits.** While playing, eight frames load ahead
  instead of three, and the NAS fetches the frames around what's on screen four at a time
  instead of two, so the tiles coming from FMI through the NAS keep up better.
- **Vantaa's 2012 guide map is left out.** Vantaa's server answers every request for it
  with an error, so it was only adding a warning to the log each day.

## 0.84.0

- **Everything is quicker again.** Filling in the ice chart's history in the background
  held up the whole app for 0.4 to 3 seconds at a time, about 40% of the time on the NAS
  (Diagnostics said "Held up 784 times, 874 s"): after every day it downloaded, it went
  through all 7,800 days since 1980 again and looked through its folders on disk. That is
  now worked out once and kept up to date (choosing the next day takes about a
  millisecond), and the disk is looked through in the background. Counting the chart's
  files and the ferry positions no longer holds the app up either. Taps, popups, the
  Stats tab and every weather layer were waiting behind this.
- **No grid in the zoomed-out chart.** Depth contours were judged one chart block at a
  time, so a contour crossing a block edge could be kept on one side and dropped on the
  other: its ends lined up along the block edges as a grid. Now each contour is judged
  whole across the edges. The NAS redraws its chart pictures once after the update, so
  the chart is slower to appear for a while the first time an area is seen.
- **No ferry cards along the bottom.** The map is clear by default; tap a ferry on the
  map or find it in the Ships tab. Settings › Display › "Ferry cards along the bottom"
  brings them back.
- **The phone's own buttons no longer cover the controls.** Home Assistant's app draws
  under Android's back and home buttons, and the panel didn't know. It now asks Home
  Assistant how much of the screen they take and keeps the time bar, the zoom buttons
  and the route panel above them. If they are still covered, Settings › Display ›
  "Room for the phone's buttons" sets it by hand (kept for that phone only).
- **The station graph has a scale.** Temperature lines and values at the side, the
  rain's amounts, and the snow depth written at its first, deepest and last day. The card
  opens at once with the station's name while the week loads, and a station looked at in
  the last five minutes opens straight away.
- **Climate history stations can be tapped,** with a hand pointer over them, and open
  the station's week. Its controls fit on a phone screen (nothing runs off the edge), and
  only the date field for the step being shown is there.
- **Historic maps say what's on the NAS.** A note in the bar: "Saved on the NAS" (down
  to the sharpest pictures), "Saved to zoom 16", "Partly saved" or "Not saved on the
  NAS"; tap it to save the area. Looking at a place keeps it at that zoom anyway, so the
  note is about zooming in from there.
- **Old maps load quicker zoomed in.** Scanned old maps hold no more detail past zoom 17,
  so closer in their zoom-17 pictures are enlarged instead of downloading up to 16 times
  as many (and the ones saved on the NAS are the ones shown).
- **The rain radar plays without stopping.** As soon as it shows, the NAS fetches the
  hour's other frames of what is on screen, and while playing, three frames ahead load
  out of sight (it was one), so the first round no longer waits at every frame.
- **Light pollution draws ten times quicker or more.** Its map pictures were worked out a
  pixel at a time (most of a second each on the NAS, with the rest of the app waiting);
  Pillow now does the same sums, in a few hundredths of a second, with the same colours.
- **One slow service no longer holds up the rest.** Map and weather tiles are fetched up
  to six at a time per service rather than six in all, so a service that hangs (the
  chart server timing out, say) no longer delays the radar or the old photos.
- An ice chart day's ice share could go missing from the sea ice day line when several
  days were read at once (the background fill and the panel); each is now kept.

## 0.83.1

- **Tapping a station is quick and looks tappable.** The pointer turns into a hand over a
  snow or climate badge, and the card opens at once ("Loading…") instead of after the
  answer. The live reading from the FMI weather station on the spot is waited on for at
  most 2.5 s (it could hold the card up to 10 s before); a card that still takes over 2 s
  is written to the log.
- **No colour around bare ground.** The snow colour now fades out where most nearby
  stations read 0 cm, so a lone snowy station no longer tints a whole region of bare ones,
  and thin snow is drawn lighter. A single deep station stands out less as a dark blob.
- **The newest day is no longer empty in Finland.** FMI publishes each day's snow depth
  the next day, so on today (and yesterday) a station shows its last reading, up to 2 days
  old, with a dashed badge, rather than nothing.
- **Each country's latest reading in the legend.** The legend says the newest day with
  readings for Finland, Sweden and Norway, and the sea ice's "held from an earlier day"
  note moved from the player into the legend too.
- The station card puts an earlier day's snow reading in its label ("Snow, Tue"), so the
  comparison with the usual fits.

## 0.83.0

- **A station's week on the map.** Tapping a snow station (or a climate station) now opens
  a small card right on the map instead of jumping to the Snow view:
  - **Three key figures:** today's snow depth against the usual, the latest day's low and
    high temperature (and how much warmer or colder the week ran than usual), and the
    week's rain and snowfall (as water) against the usual.
  - **One graph for the week:** the day's low to high temperature as a shaded band (red
    above 0 °C, blue below, 0 °C dotted), rain as blue bars and snow depth as a line.
  - **Now:** temperature and wind from an FMI weather station on the same spot.
  - Where the snow post has no thermometer (common in Sweden), the nearest one within
    15 km is used and named.
  Tap the snow figure (or the graph) to open Snow history, the temperature or rain figure
  to open Climate history. The card shows the week up to the day on the time bar, so a
  past winter's week can be looked at too.

## 0.82.0

- **A calmer map.** The ordinary map is an overview again, and the sea detail lives on
  the chart:
  - **No trails behind ships.** Tap a ship and its whole trip since port shows, as
    before. Layers › Traffic › **Trails behind ships** brings back the last hour behind
    every ship.
  - **Every ship the same small mark.** Your ferries and fleet ships now get the small
    triangle other ships always had (a dot when lying still), the same size, a little
    smaller zoomed out. Your ferries keep their colour and name tag.
  - **Sea detail on the chart only.** Harbours, faulty lights and buoys, nautical
    warnings, sea weather warning areas, bridges and locks and speed limit areas now
    show only on the Chart. Map, Satellite, Terrain, Recent and Historic show ships,
    places and the weather you switch on. A sea weather warning for your own waters
    still shows in the weather pill. Layers › **Sea details on every map** brings them
    back everywhere. Speed limit areas still show on any map while you plan a route.
- **A calmer chart zoomed out.**
  - **Faulty lights and buoys** show from zoom 11, where the chart draws its buoys and
    lights, as a smaller see-through ring. There were dozens along the coast at zoom 8.
  - **Nautical warnings** are smaller and see-through. Zoomed out, diamonds that would
    overlap merge into one with their number; tap it to zoom in to them.
  - **Bridges and locks** show from zoom 10 (was 9), a little smaller.
- **Layers is tidier.** Everything that shows only on the chart is in one group, with the
  new **Sea details on every map** switch at its end. Nature reserves moved to **On every
  map**, where they already showed. The map key explains the ship marks and the merged
  warning signs.
- Fixed: after a fleet ship was tapped and closed it no longer sits on top of your own
  ships, and the 24-hour trails while editing areas no longer shrink to an hour as new
  positions come in.

## 0.81.6

- **The empty strip in the Bay of Bothnia is filled.** Between Finland's and Sweden's
  depths a strip up to 10 km wide, from Tornio down towards the Kvarken, never got any
  depths at any zoom and stayed plain white. The add-on's outline of Finnish waters ran
  west of the real border there, so the Swedish depths stopped at that line while
  Traficom's stop at the border itself. The outline now follows the real border (the
  territorial sea round Kataja and the 1972 Finland-Sweden continental shelf line), and
  the Swedish side up there is built again by itself after the update.
- **A calmer Bay of Bothnia zoomed out.** Out there the sea is a flat 10-30 m, and the
  20 m line wanders round every rise of the seabed, so zooms 8-10 were a maze of small
  blue rings and scraps. Zoomed out, only depth lines a few km across or more are drawn
  now (closer in, every one as before).

## 0.81.5

- **No snow colour where there is no snow.** Since 0.79.2 the live snow map had borrowed
  the much wider blend meant for the Decades pictures, so a deep-snow station 150 km away
  tinted places that had 0 cm (Åland, for example). The map uses its own narrow blend
  again, leans on the nearest station, and leaves anything under 1 cm uncoloured.
- **The latest day loads faster.** The usual depth for each station was worked out again
  on every map request while old winters were still downloading. Each station's usual is
  now kept until that station's own file changes.
- **Snow stations can be tapped where a weather station sits on top.** At Mariehamn (and
  other places with an FMI weather station at the same spot) the weather marker took the
  tap. A tap on a snow badge now always opens that snow station.
- **The player and the ship cards tuck away.** A small arrow tab on top of the time bar
  (or above the ship cards when no player is shown) slides them down out of sight. A pill
  at the bottom brings them back and keeps showing the day or time while hidden. The
  choice is remembered in this browser.

## 0.81.4

- **The sea ice chart covers the same water at every zoom.** Zoomed out (zoom 8 and
  out) the ice chart was drawn from simplified outlines that dropped the small islands
  cut out of the ice areas, so the ice ran over the archipelago (Kustavi, Turku) until
  you zoomed in. The full outlines are now used down to zoom 6, and an area whose
  simplified outline lost any island is always drawn in full.
- **The value box closes.** Tapping the map while the "No ice" (or any other value) box
  is open now just closes it instead of opening a new one where you tapped. Panning or
  zooming closes it too, and a "No ice" box goes away by itself after a couple of seconds.

## 0.81.3

- **Tidier snow map on a phone.** Zoomed out over the Nordics, the snow layer drew a badge
  for every station it could fit and a ring for every other one, hundreds in all. Now:
  - **Badges:** zoomed out there are only a few, well apart and further apart on a phone,
    and none half off the screen edge.
  - **Crowded-out stations:** they get no mark until zoom 7, and bare ones none until
    zoom 8. They are small dots, not rings.
  - **The colours:** the snow colours already show the spread, so that is what you see
    zoomed out.
- **A value read off the map closes when the time changes.** The bubble from tapping the
  map (for example "No ice · Ice chart 23 Nov") stayed open over the map while the time bar
  moved on, showing a value for another day.

## 0.81.2

- **Land outside Finland is painted again.** On the drawn chart the Swedish (and
  Estonian) land and islands came out see-through, so the map under the chart showed
  instead: around Haparanda the islands looked like white holes in the sea and the
  coastline like loose black scraps. The land abroad was drawn the opposite way round
  from the base map's land under it, and where both were drawn they cancelled out. All
  land now goes the same way round, so it always shows as tan. Zoomed-out tiles are made
  again after the update.

## 0.81.0

- **One playback for all the time layers.** The play bar now plays every layer that is on
  together, on one shared timeline: the ice chart with the snow, the ice with the climate
  history's days, or the snow with the temperature forecast.
  - **Pick what to play** with the button next to the date: Latest (as before), this or
    last winter, any winter, any year, every year on one date (12 February since the
    records began, say), or your own dates. Step by day, week, month or year (Auto picks
    the finest that fits the slider), at ½×, 1×, 2× or 4× speed.
  - **Each layer shows its own day, month or year.** Snow and the climate history are
    read for any day as the bar gets there. The ice chart comes only twice a week early
    and late in the winter, so on the days between it keeps its last chart for up to 4
    days, greyed, and the line under the bar says so ("Sea ice: Mon 3 Nov 2025 (held)"). On a
    monthly step the chart nearest the date is used, and named. A layer with nothing for
    that time says so too ("Temperature: only recent hours and the forecast").
  - **Thin lanes under the slider**, one per layer, show where it has its own frames
    (solid) and where an earlier or the nearest one stands in (dotted).
  - The snow's and the climate's own day, month and year pickers now move the same bar.
    The ice chart's day picker puts its winter on the bar, as before.
- **Two layers on the same ground.** Land and sea each show one layer's colours. When a
  second layer would colour the same place, it is drawn as contour lines instead:
  - Snow depth as depth lines (the snow edge bold), temperature as isotherms every 2 °C
    (0 °C bold), the climate as lines of warmer or colder than usual.
  - Temperature with the ice chart: temperature colours the land, with isotherms over
    the ice. Temperature with snow: temperature colours the sea, with isotherms over the
    land. The newest layer switched on gets the colours when two want the same ground.
  - A layer that can't be drawn as lines (the waves with the ice chart, say) waits, and
    the line under the bar says which layer has its place.
  - In the weather panel, each of these layers has **Draw as: Auto, Colours, Lines** to
    choose yourself.
  - The legend shows both colour scales (marked "land" or "sea") and a line for each
    layer drawn as lines.
- **Climate history by the day and the week.** The climate layer can now step day by day
  or week by week as well as by month and year: temperature and rain against the usual.
  The usual for a day comes from the station's 1991–2020 monthly averages, eased from one
  month to the next, and the legend says so. A week's rain is only given when every day
  of it was measured; nothing is filled in.
- **The climate colours follow the real coast.** They were cut with the drawn chart's
  water, which has holes zoomed out where its areas aren't downloaded yet. They now use
  the same Natural Earth land as the snow (the drawn chart's own coast zoomed in).
- Fixes: the temperature scale's numbers below zero were bunched at its left end; the
  colour scale no longer hides behind a taller play bar or the side panel; with a
  forecast layer on, the bar starts at the current hour instead of the ice chart's day.

## 0.80.0

- **Sea ice back to the winter of 1980-81.** Before SMHI's charts (November 2017), the layer
  now uses the same ice analysts' charts digitised by the Finnish Ice Service (Copernicus'
  reprocessed Baltic ice charts, 1 km): how close the ice is and how thick, for every day
  that was charted. The calendar goes back to 3 November 1980, and picking a day puts that
  winter on the play bar. These older days have no ridge marks and look a little softer
  than the newer charts. Tap the ice for its cover and thickness.
- Older winters were charted only on some days. The NAS finds which ones by asking for
  one small picture a day (about 7,700 days, done in roughly 15 minutes), and they appear
  on the calendar as they are found. It then reads them in the background: the winter
  you're looking at first, then SMHI's since 2017, then every older winter, newest first.
  Everything is kept on the NAS for good (roughly 1-2 GB for all winters).
- The overlay list is sent compressed (it now carries every day since 1980).

## 0.79.4

- **Sea ice: every winter since 2017.** The calendar now goes back to November 2017, where
  the ice services' open ice charts begin. Pick any day and its winter goes on the play bar.
- **Past ice charts open fast.** While Sea ice is on, the NAS downloads every chart since
  2017 in the background, one at a time (about 1,500 days, 1-1.5 GB, done in a few hours),
  starting with the days after the one you're looking at. Charts are kept for good, so
  any day then opens from the NAS's own copy. The month listings are kept on disk too.
- A day still being downloaded no longer leaves the map blank: its tiles are asked for
  again until they're ready, without moving the bar.

## 0.79.3

- **Snow depth on the Decades maps.** A switch at the top of Decades picks what the maps
  show:
  - **Snow days:** as before.
  - **Midwinter depth:** the average depth from December to February.
  - **Deepest:** each winter's deepest snow, averaged over the decade.

  Then and now shows the change in cm (orange less, blue more), and the sentence and
  tooltips follow the choice. All three use measured readings only.

## 0.79.2

- **Smoother Decades maps.** The Then and now and decade-by-decade maps showed a round
  blob around each station. They now blend the stations much more widely, about 170 km
  instead of 55. They weight by inverse distance, so no station gets a flat disc. Land
  more than about 200 km from any station fades out gently instead of in a ring. The
  colour on Then and now is now equally strong at every value, so small changes no longer
  look like holes.
- **Norway downloads no longer get stuck.** MET Norway's Frost answers "412" when a station
  has no snow depth for a stretch of years, for example before its sensor was put up. That
  was taken as a failure, so the same station was retried over and over and Norway stopped
  at 10 stations. A 412 now means "no readings then", and the download moves on.

## 0.79.1

- **Snow history fills in between readings, clearly marked.** Some stations measured only
  every week or two, or about twice a month in the 1970s and 80s. Höglekardalen is one,
  and it showed as scattered dots. Now the station view fills the days between two
  readings up to a month apart with a straight line. It does this only when both readings
  had snow, or both had none. Between a bare and a snowy reading, the day the snow came is
  unknown, so those days stay empty. Filled-in days are never shown as if measured:
  - **Every winter:** a filled-in day is a thin line through the middle of its row, and a
    measured day fills the whole row.
  - **Through the winter:** filled-in stretches are dotted and measured ones solid.
    Tapping one says "≈ N cm, filled in".
  - **Winter by winter:** a partly filled-in winter has a striped bar, and tapping it says
    how often the station measured that winter.
  - **Records and usual:** the record line comes from real readings only. A note says how
    many of the winters behind the usual were partly filled in.
  - **Maps and Decades:** these use real readings only, as before.

## 0.79.0

**Snow over the decades.** A new **Decades** tab in the Snow view shows how the snow has
changed across Finland, Sweden and Norway as a whole, not station by station:

- **Then and now**: one map coloured by how many more or fewer snow days a winter the
  last 15 winters had than 1961–1990 (orange fewer, blue more), with a sentence for the
  middle station and how many stations lost or gained. Hover or tap for a station's
  numbers; a tap opens it.
- **Decade by decade**: a small map for each decade from the 1960s to now, coloured by
  the average snow days a winter (1 cm or more on the ground), side by side on one scale.
- The maps blend the stations the same way as the map layer, cut to land. A station
  counts for a decade with at least 4 fully measured winters in it. Worked out on the NAS
  once a day from the saved history (a few seconds), nothing new is downloaded.
- **One marker per station on the snow map.** The depth now sits right on the station
  as an oval filled with its snow colour and a white outline, instead of a badge above a
  dot; stations crowded out of a label keep a small dot.
- **The snow fill follows the real Russian border** (Natural Earth's border line, ~330
  points) instead of a rough hand-drawn one, so Finland's eastern edge is as smooth as
  Norway's coast.
- **Coast at full detail, softened zoomed in.** The land outline is no longer rounded to
  ~1 km (which merged sea into land and dropped pieces of islands, as round Åland), and
  zoomed in its edge is blurred a little, as the outline is only good to a few hundred
  metres.
- **Sharp coast in Finnish waters.** From zoom 9, where the drawn chart's data is on the
  NAS, the snow is cut along the chart's own coastline, skerries and all; Natural Earth's
  outline is used everywhere else.

## 0.78.3

- **Stopped stations are marked.** In the snow station list, a station that no longer
  measures shows its years ("1967–1979") instead of "since 1967", greyed, and is listed
  after the stations still measuring under "Stopped measuring (history only)". You can
  still open them for their old winters.
- The Snow view opens on the nearest station that still measures. If it had remembered a
  stopped one (which could happen while the history was still downloading), it picks
  again.

## 0.78.2

- **Snow map is one smooth fill over the land.** The snow between stations is now a
  smooth blend of the nearby stations (no more round blobs with gaps), worked out in
  kilometres on a grid fixed to the map, so it no longer changes when you pan. It covers
  only the land of Finland, Sweden and Norway: no snow over the sea, Estonia, Denmark or
  Russia. Thin snow shows too (a lavender tint from 1 cm), so a few cm in the south no
  longer looks like nothing.
- **More Swedish stations.** SMHI's stations are now picked one per ~22 km patch instead
  of ~50 km, so several times as many Swedish stations are followed. Their history
  downloads in the background, the same as before. Norway gets the same denser pick once
  the client ID is in.
- **Every winter since…**: this winter and the winters you compare get a thin outline
  round their whole row (white for this winter, the compare colour for the others), so
  they're easy to find, not just a small tick at the row's start.

## 0.78.1

- **Sea ice playback no longer flickers to nothing.** Early and late in the winter the
  ice services draw their chart only twice a week (Monday and Thursday). The days in
  between came from the old Copernicus picture, which is often empty at this time of year
  ("came back empty"), so playback flashed between ice and nothing. Now the bar steps
  through the chart's own days, and uses the old picture only where there is no chart
  within four days. Days that still can't be read are skipped when playing.
- Playing waits up to 15 s for a day drawn on the NAS. The NAS fetches the next few
  charts ahead and keeps a whole winter of them, dropping the least used first. While the
  coast is still loading, the ice shows uncut instead of blank.

## 0.78.0

**Climate history** for Finland and Sweden: temperature, rain, frost, heat, the growing
season, wind and sunshine, as far back as each station's open records go.

- **The Climate view** (Weather sheet › Climate history, or tap a station on the climate
  layer). It opens on the station with a long record closest to you, and the station list
  puts the longest records first (Stockholm from 1756, Helsinki from 1844):
  - **This year so far** against the usual, and how much warmer the last 10 years were
    than 1961–90.
  - **Warming stripes**: one bar a year since the records began, blue colder and red
    warmer than 1991–2020, or brown drier and teal wetter for rain.
  - **This year day by day**: each day's mean against the usual range, with the record
    high and low of every date. A second view shows the rain so far against the usual.
  - **Every month since the start** as a grid, so mild winters and hot summers stand out.
  - **Year by year** for 17 measures, each with its trend since 1961: temperature, rain,
    hot days (25 °C), tropical nights, frost and ice days, growing season, frost-free
    days, winter and summer temperature, warmest day, coldest night, heavy rain, wettest
    day, gale-force gust days, wind and sunshine.
  - **Records**, nearby stations, and a second tab ranking every station by last month.
- **Climate history map layer** (Weather › On top): colours the land by how much warmer
  or wetter than usual a month was. The time bar plays the last 13 months, and you can
  pick any month or whole year back to the start of the records. Tap a station to open it.
- **Sources** (open data, no key): FMI daily temperature and rain for every station back
  to 1959, plus FMI's monthly records for the stations that reach further back; SMHI daily
  and monthly records (one station per area, joined with closed stations nearby); ERA5
  reanalysis through Open-Meteo for wind and sunshine since 1940, fetched for a station
  when you first open it.
- **Fetched once, stored once.** FMI's daily request now carries the snow depth too and
  hands it to the snow history, so the snow history no longer asks FMI separately.
- Everything is small numbers in /data/climate (about 50–80 MB when complete) and is kept
  in Home Assistant backups. It fills in slowly in the background over about a day, and
  only the station on screen is read into memory.

## 0.77.0

Snow history for all of Finland, Sweden and Norway.

- **Lapland and northern Sweden are in.** FMI's stations north of 66° N (Rovaniemi to
  Utsjoki) are fetched as their own band, so the southern history already on the NAS is
  kept and only the north is added. SMHI now covers all of Sweden up to Kiruna.
- **Norway**, from MET Norway's Frost service: one station per area of mainland Norway,
  each station's whole record. Frost needs a free client ID (just an email address at
  frost.met.no); paste it in the box at the bottom of the Snow view. It is kept with the
  app's settings and left out of Copy diagnostics.
- **Closest stations.** The station list puts the nearest first, measured from the device
  you're using (the browser asks once for its location; it only can on https), else your
  phone's position in Home Assistant when seen in the last 3 days, else the map's centre,
  and says which. "Today
  everywhere" starts with the 8 stations closest to you, with their distances, and each
  station's page has **Nearby stations** with today's snow at its neighbours, so you can
  see whether a station agrees with the ones around it.
- **Snow on the map, any day since 1959.** The Snow depth layer (Weather sheet) now has a
  date picker with day steps and Back to now, and two colourings for the whole land area
  between stations: **Depth**, or **Against the usual** (blue more snow than usual for that
  date, orange less, from each station's 1991–2020 normal).
- **Snow history is kept in Home Assistant backups.** It is only numbers (about 30–40 MB
  for all three countries), so it is no longer left out of backups and can't be lost.

## 0.76.0

**Snow history.** The daily snow depth at the weather stations of Finland (all of FMI's
south of 66° N, Åland included) and Sweden (one SMHI station per area up to Umeå), back to
1959 where the records reach.

- **Weather › Snow history** opens a view of one station's winters: today's depth against
  the usual for the date ("Deeper than 72% of winters on this date"), snow days so far,
  this winter's deepest, the record and the trend.
- **This winter against the usual**: the depth day by day over the middle half and 8
  winters in 10 of 1991–2020, the usual (median) and the record for each day. Compare up
  to three other winters: last winter, the snowiest, the least snowy, the deepest, or any
  winter from the list. Touch or hover the chart to read a day.
- **Every winter since 1959**: one stripe a winter from October to May, coloured by the
  depth, so the long and short winters show at a glance. Tap one to compare it.
- **Winter by winter**: snow days, the deepest snow, days with 25 cm or more, or the
  midwinter average for each winter, with the trend ("down about 5 days a decade") and the
  1961–89 average against the last ten winters.
- **Records**: deepest snow, most and fewest snow days, earliest and latest snow, the
  longest lasting snow, winters with under a week of snow.
- **Today everywhere**: the latest depth at every station, north at the top, with the
  usual depth for the date marked and how far above or below it is.
- **Snow depth on the map** (Weather, October to May): today's snow blended over the land
  from the stations, from pale ice blue to deep violet, with each station's depth on a tag
  and a small arrow when it is well above or below the usual. The time bar plays the last
  three weeks. Tap a station to open its history.
- The history comes in slowly in the background on first start (this winter within a
  minute, back to 1959 over a couple of hours) and then only the last weeks every 6 hours.
  It is about 25 MB on disk, left out of Home Assistant backups (it is fetched again).
- Weather time bars over many days show a date every few days instead of every day's name
  on top of each other.

## 0.75.0

A polish pass over the whole app.

- **The ship chips say how a ship just went past Porkkala.** For an hour and a half after
  the passage a chip reads "Inner route 12 min ago" (in the inner route's orange) or
  "Outer route 12 min ago". When a ship takes the inner route while the map is open, a
  short note says so at the top of the map. The phone alert is unchanged.
- **The inner route alert is tried again if sending fails.** If Home Assistant is busy
  or restarting at that moment, the alert is sent again after 15 and 45 seconds instead
  of being lost, as long as the passage is under 10 minutes old (the log says so).
- **Today off Porkkala** in the Ships tab, under your ships: every passage today, newest
  first, with the time, the ship and which way ("16:22 Cinderella · inner route, to
  Helsinki"), the inner ones in orange.
- **Ship names no longer sit on top of each other.** A name that would cover another moves
  to the ship's other side, and when neither side is free (ships side by side, say in
  port) the names share one label: "Serenade · Symphony".
- **The night sky note folds away.** After 15 seconds, or as soon as you touch the map, it
  shrinks to a small ✨ button; tap that to read it again. It no longer covers the map
  type list.
- **Dark mode: map popups are dark too.** Chart objects, What's here and pins had light
  text on a white popup, which was hard to read.
- **Dim the map in dark mode** (Settings › Display, off unless you switch it on): the map
  and chart are shown darker at night so they don't glare.
- **Keyboard keys on a computer**: M menu, S stats, L layers, W weather, R route tool,
  A all ships, 1–4 your ships one by one, / search, Esc closes. Press ? to see them.
- **When the NAS can't be reached** (restarting, Wi-Fi gone), the weather pill says
  "Can't reach the NAS, retrying…" instead of only turning its dot red.
- **After an update of the app**, a page that was left open (the phone app keeps it for
  days) shows "Updated to 0.75.1 · Reload" so the new version is one tap away.
- Planning a route: a tap on a warning, faulty light, pin or aircraft adds a route point
  there (as a tap on a ship already did) instead of opening its card.
- Stats: the inner route outlook shows the next four sailings, with "Show all" for the rest.
- Layers: the map key folds away (it remembers whether you left it open).
- Faster: the panel asks the NAS for three fewer things when it opens (no duplicate
  refresh, and the old pictures' coverage only once Historic is opened). Settings'
  refresh no longer lists every chart file on disk each time, nor counts all stored
  positions. The NAS's answers (ship tracks, the state, the map list, the page itself)
  now go out compressed, about a quarter of the size on the phone's connection. Time labels on the time bar, playback and weather are quicker on the phone.
- **Copy diagnostics now says what holds the app up.** A small watcher notices when the
  app is busy for more than a third of a second at a time and notes where in the program
  that was, so a slow spot on the NAS can be found from the report.

## 0.74.0

- **Sea ice is now one layer, drawn from the ice services' daily ice chart** (SMHI and
  FMI, the chart the icebreakers use). Each ice area is a sharp shape in the chart
  colours of how close the ice is, fast ice is grey, ridged ice has small roof marks
  (denser the heavier the ridging), rafted ice slanted strokes and brash barriers crosses,
  and from zoom 7 each area says how thick its ice is in cm (e.g. "20-45"). Tap the ice
  for what it is: "Very close drift ice, 9+/10 cover, heavily ridged ice, 20–45 cm thick".
- **Slide and play through the winter** with the same time bar as the other weather layers
  (months under the slider). The calendar, Newest and Last winter stay under the switch:
  picking a day moves the bar to it, and to that winter.
- **Cut to the sea** like the other sea layers, so islands and the coast show through.
- The old "Sea ice" picture layer and the separate "Ice chart" are folded into this one
  (a browser that had either on keeps it on). The Copernicus picture is only used for
  days the ice chart doesn't have.

## 0.73.0

- **New map type: Recent.** Sentinel-2 satellite pictures (10 m) from the last two
  months, by day, to see how a place looks now: ice, snow, building sites, algae, a new
  pier. The bar shows the day big (how long ago, the pass time, how cloudy it was and how
  much of the view it covers). A line of the last two months has a mark for each day
  with a picture where you are looking (tall and blue when clear). Tap or drag along it,
  or use ‹ ›, to pick a day. "Clear only" skips the cloudy days. Moving the map shows the
  newest clear day there, unless you picked one.
- Today's satellite view stays underneath, greyed out, so it's plain where that day's
  picture stops. Fade lets it show through. Pictures show from zoom 8; past zoom 13 they
  are enlarged (10 m pixels).
- The pictures come free and without a key from Microsoft's Planetary Computer
  (Copernicus Sentinel-2 L2A), with the colours lifted a little since the raw picture is
  very dark in the low northern sun. The NAS keeps what you've looked at (up to 300 MB, in
  `recent`, left out of backups).

## 0.72.2

- **Harbours are just small dots when zoomed out** (below zoom 13): blue on the map and
  satellite views, the chart's red on the chart. The sailboat symbol comes back from zoom
  13 (small, with the name) and full size from zoom 14. Tap a dot for the harbour's card.

## 0.72.1

- **Places ashore and harbours no longer clutter the map.** Each kind of place ashore now
  starts at its own zoom: lean-to shelters, huts and campsites from 12, campfire sites and
  saunas from 13, drinking water from 14 and toilets only from 15. They are small,
  see-through round symbols drawn under the ships and harbours, and places that would
  touch on screen share one mark, with little coloured dots for the other kinds there.
  Tap it for the list (nameless ones counted, "Toilet ×3") and Zoom in.
- Places right at a harbour fold into the harbour: its card says "Ashore here:" with the
  kinds. Below zoom 14, harbours that would overlap show as one (the one with the most
  services), and its card lists the others "Close by". Harbours are smaller when zoomed
  out and slightly see-through on the map and satellite views.
- Layers › Places to go ashore has a switch per kind (shelters, huts, campsites, campfire
  sites, saunas, drinking water, toilets), remembered in this browser.
- Simulator: FW_FAKE_ASHORE_N and FW_FAKE_HARBOURS_N fill the coast for testing this.

## 0.72.0

- **Enhance** switch in the Historic bar (on by default) for old aerial photos:
  - Evens out the patchwork of lighter and darker photo frames.
  - Stretches the flat grey contrast, keeping the overall brightness.
  - Sharpens a little.
  - Your browser does the work while drawing, so the NAS does nothing extra and the stored
    originals stay as they are. Switch it off to see the photos untouched.
- The NAS measures each photo's brightness across its area once, the first time after the
  update. Enhance applies to each photo as soon as its measurement is done.

## 0.71.1

- **Ice chart shows on the zoomed-out map again**: the ice was cut to the drawn chart's water,
  and where the drawn chart had no water yet (zoomed out, or still downloading) the whole tile
  was cut away, so nothing showed and no error either. Zoomed out (below zoom 9) the ice chart's
  own 1 km land mask is used, and closer in it's shown uncut whenever the drawn chart's water
  would leave almost none of it.
- **The day line says how much ice that day has**, for example "Showing Wed, 14 Jan 2026: ice
  on 12 % of the sea, up to 60 cm thick", "no ice in this chart", or in red why it couldn't be
  read.

## 0.71.0

- **Old photos and maps are kept for good on the NAS**, so they keep working if a
  municipal or national service changes or shuts down. Tiles you have looked at are stored
  in their own place (outside Home Assistant backups) and never thrown away for age. Each
  is checked again once a year, and the stored copy is replaced only by a good new one:
  if the service fails, says "nothing here" or sends something unreadable, the old copy
  stays. The satellite archives' past years (Esri Wayback, Sentinel-2) are kept the same way.
- Layers a service stops listing stay in the year bar, showing what was kept.
- **Save area** in the Historic bar: store the whole view ahead, for the year shown or all
  years here, at Streets, Houses, Sharp or "Best each has" detail (default; old map scans
  stop at zoom 17, where they have no more detail). It shows the number of tiles and rough
  size first, then a progress bar, and can be stopped (what was saved stays).
- **Space** setting in the same panel: how much of the disk old photos and maps may take.
  It only offers sizes the disk has room for, and until you pick one it uses the largest
  that's at most half the free room. When it's full, the pictures unseen longest make room.
- **Your home area is stored in the background**: all of Kirkkonummi's old photos and maps
  (including Porkkala) at the sharpest zoom that fits in the space, coarse zooms first.
  It goes on to sharper zooms by itself when the space or the disk grows. Saving a view
  yourself pauses it.
- Old photos are stored at higher picture quality (they are often the only copy).
- Safe with millions of stored tiles: the clean-up uses little memory and runs once a day,
  and saving stops before the disk runs short of space or files.
- The drawn chart's downloaded areas are no longer deleted for age either: they are only
  replaced by a newer download.

## 0.70.1

- Passage replays from Stats are drawn like a ship's voyage: the line coloured by speed,
  no dots every 10 minutes, and tapping anywhere on it shows the speed and time there.
- A replay shows the whole trip from Stockholm to Helsinki or back. The call at
  Mariehamn or Långnäs on the way no longer ends it (only a stop of an hour or more
  counts as the end of a trip).
- The same goes for a ship's live voyage: leaving Mariehamn or Långnäs doesn't start a
  new voyage, so the track on the ship card runs all the way from Stockholm.

## 0.70.0

- **Search finds everything, and says what each result is**: the map's search box now finds
  ships (your own, the ones you follow, and any ship in Digitraffic's list by name, MMSI or IMO
  number), named lights, lighthouses, buoys and marks from the drawn chart, harbours, places to
  go ashore, nature reserves, weather stations, opening bridges, locks and canals, your pins and
  saved routes, island and village names, coordinates, and even the app's own layers, weather
  layers, map types and menu tabs. Every suggestion has a coloured icon and a label (Ship,
  Lighthouse, Spar buoy, Harbour, Nature reserve, Weather station, Layer…), with the ship's
  type and length or the distance from the map's middle beside it.
- Picking one does the right thing: a ship opens its card where it is now (another ship shows
  where Digitraffic last heard it, with its photo and links), a station opens its readings, a
  reserve its outline and card, a layer is shown in Layers, a weather layer is switched on.
- Lights and marks are found in the chart areas already downloaded; the first search after
  the update indexes them in the background (a few minutes on the NAS, then only new areas).
- Arrow keys move through the suggestions on a computer; the night-sky note no longer covers
  the search box.

## 0.69.0

- **Kirkkonummi and Porkkala in Historic maps**: the municipality's own photo flights from 1944
  (just before the Soviet lease), 1954-56 (just after it was handed back), 1976-77, 1983,
  1992-93, 1998-99, 2005-06, 2011 and 2017, and its old maps: King's map 1776, the 1840s parish
  maps, Senate atlas 1870, parish map 1932-43 and basic map 1960.
- **Sipoo 1987** aerial photo.
- New switch in Layers: **Porkkala lease area 1944-56**, the border of the Soviet naval base.

## 0.68.0

- **Then & now is now Historic maps**, with a calmer, clearer bar: Aerial photos and Old maps
  tabs that count what covers the place you're looking at, big previous/next buttons round the
  year, and a timeline drawn to scale where each available photo is a tick and each map series a
  bar across the years it was drawn. Drag the knob or tap a tick to jump.
- **Only what covers your view**: previous/next and the timeline offer just the photos and maps
  that actually have a picture in the middle of the screen at this zoom. Where nothing fits you
  get the nearest places that have something, and a dashed line shows where the shown year ends.
- **No more white boxes or black frames**: the photo and map services' white backgrounds and the
  black collars baked into the photo mosaics are cut away on the add-on, so old pictures blend
  into today's map instead of sitting in rectangles.
- **Compare with what you like**: Satellite, Map or Terrain today, or any other year here.
  Side by side puts a slider between the two; Fade blends them.
- **Much more coverage**: the Land Survey's old maps for all of Finland (Senate atlas 1871-1919,
  parish maps, Russian topographic maps, basic maps per decade 1947-1997 and more, Kirkkonummi
  and Porkkala included), Vantaa's King's map 1776 and old Vantaa photos and maps, more Helsinki
  maps, Turku photos back to 1939 and its address and office maps, and Estonia's old maps and
  photos (Soviet maps and sea charts, 1993 on photos), reprojected from the Estonian grid.
- Old tiles from earlier versions are cleared once, so nothing is shown with the old frames.

## 0.67.3

- **Blue-green algae switch on at once**: the switches answer straight away and can be switched
  off again at once. The reports used to hold the switch (and the whole weather list) until a
  whole summer of reports had come from SYKE, which takes over a minute; now they load in the
  background with "Loading…" under the switch and show up by themselves.
- The reports come several weeks at a time (about three times faster the first time), are read
  as they come so a summer's raw records never sit in memory together, and are kept on the
  disk: last summer is fetched once and never again, and in season only the newest days are
  asked for.
- Switched off, a layer's requests still on their way are dropped. A paused time bar no longer
  loads a second, unseen frame (the algae map used to load the first day of summer as well).
- Any weather layer whose source is slow no longer holds up the others.

## 0.67.2

- **Ice chart says when it can't load**: if the NAS can't download FMI's ice chart, the
  layer's switch now keeps saying why (it used to say it once and then show nothing at all),
  the app's log says how many of the chart's pieces failed and why, and it tries again after
  two minutes instead of ten.
- **Much smaller download for the ice layers' day list**: the ice chart and sea ice now ask
  Copernicus for their own product's list of days (about 0.2 MB). They used to get the list of
  every Copernicus layer, over 80 MB, every three hours.
- A day whose chart comes back without any sea in it is no longer kept as "no ice"; it's read
  again later.

## 0.67.1

- **Tidier map buttons on the phone**: one even column of square buttons down the right side
  (menu, map type, weather, ruler), like a car's map buttons. The map type is now a layers button
  that opens the list beside it. The weather pill sits alone in the top left, level with the
  menu, with the chart style under it when Chart is on. Everything is the same height and shape,
  and the search and locate buttons lower down match. Desktop is unchanged.

## 0.67.0

- **One-finger zoom on the phone, like Google Maps**: double-tap and keep the finger down, then
  slide down to zoom in or up to zoom out, around the place you tapped. A plain double tap still
  zooms one step in, and a tap with two fingers zooms one step out. With the route tool open,
  the first tap of a double tap no longer leaves a route point behind.
- **Tapping a ship keeps your view**: the map no longer jumps out to the whole trip. On a phone
  the ship's card opens low (drag it up for everything), and the map only moves if the ship
  would be hidden under the card. Picking a ship from the Ships list or the chips centres it.
  "Show whole track" on the card still shows the whole trip; alerts and ship links still do too.
- Opening the weather, conditions or the menu closes a map popup left open on top of it.
- Phones: tonight's sky note stays out of the way while a ship card, the route tool or
  conditions are open.
- Computers: the ship chips stop short of the +/− zoom buttons (they slid under them with the
  menu open); the app's name no longer wraps in the top bar.

## 0.66.0

- **Then & now reaches the whole country.** Two satellite archives now fill every place the
  cities' own photo flights don't cover: Esri's imagery archive (one release per year since 2014,
  down to house level) and Sentinel-2 cloud-free yearly pictures (2018 on, 10 m). The cities'
  sharper photos lie on top where they exist.
- More photo flights: the Helsinki region's joint flights (also Kirkkonummi with Porkkala, Kerava,
  Tuusula, Nurmijärvi, Sipoo; 2015 on), Turku (2005 on, older if the service lists them), Tampere
  (1946, 1966 … if its service lists them), Oulu, the Land Survey's older orthophotos where
  Paituli draws them, and Estonia's orthophotos since 1993 with its old maps back to the 1800s.
  Each service's layers are read from its own list once a day; Settings shows what was found.

- **Property ids** are now written by the app from the Land Survey's id points: sharp at every
  zoom, one size, never cut off or piled up, from zoom 15; tap one to copy it. (The old picture
  tiles only stand in if the id points can't be had.) Property boundaries are a little lighter.
- **Building ages for all of Finland**: outside the capital region the dots come from the
  national building register (Ryhti); the capital region keeps HSY's register with addresses.
- **Satellite today (NASA)** did nothing when the one satellite it asked had no picture. It now
  tries five satellites (NOAA-20, NOAA-21, Suomi NPP, Terra, Aqua), today's picture and then
  yesterday's. Best zoomed out; in midwinter the sun is too low for a picture this far north.
- **OpenStreetMap layers** (harbours, places ashore, nature reserves): when the main server is
  busy, three other servers are tried, twice round; a first download that fails is tried again
  in five minutes; Layers shows a short plain message instead of the server's error text.

## 0.65.1

- **Automatic routes go through narrow sounds**: a marked fairway through a sound too narrow for
  the planner's grid (Barösund, for one) was closed to it wherever the fairway's line ran
  slantwise, so the route went round by the outer skerries and the sailboat got "No way found".
  The water right beside a fairway's line now counts as open, so the fairway is always a way
  through for a boat it is deep enough for.
- **Plan this whole route…**: the Straight / Fairways / Automatic switch only sets how new legs
  go. When a route is already drawn another way, a button under the switch now plans all of it
  the chosen way (your numbered stops stay; Undo brings the old route back).

## 0.65.0

- **Places to go ashore**: a switch in Layers › On every map shows lean-to shelters, campfire
  sites, wilderness and day huts, campsites, saunas, toilets and drinking water along the coast,
  from OpenStreetMap, from zoom 11. Tap one for what's there (fireplace, firewood, free or fee).
  Downloaded once a month like the harbours, and left out of backups.

## 0.64.0

- **What's here** lists the three nearest harbours (tap one to go there) and stays clear of the
  top bar and ship cards on a phone; five forecast hours on a phone, six on a computer.
- Find a place: one close button (no second clear cross on phones).

## 0.63.0

- **Place links**: What's here has a Link button (share sheet on the phone, copy on a computer):
  the link opens the app at that place with What's here open (`#at=lat,lon,zoom`).
- **Pins from GPX**: Layers › My pins › "Add waypoints from a GPX file" takes the plotter's
  waypoints (or another app's); Garmin symbols pick the kind (fishing, anchor, danger, …), and a
  place already pinned with the same name isn't added twice.
- Map key lists this device's GPS dot and your pins.

## 0.62.0

- **Satellite today (NASA)**: a switch in Layers › On every map lays NASA's daily satellite picture
  (VIIRS, about 375 m, today's after the afternoon pass, else yesterday's) over any map: sea ice,
  algae blooms, snow and clouds as they really were. Kept 3 days.
- **Ship traffic density (EMODnet)**: where ships go, from EMODnet's yearly AIS map (all ship types,
  the newest year the service has; its layer name is read from the service's list each day).
- The map catalogue can now hold daily pictures ({date} in a template) and keep only a service's
  newest year of a layer.

## 0.61.0

- **Where am I**: a locate button (bottom right) centres the map on you: this device's GPS when the
  browser allows it, else your phone's position from Home Assistant. Tap again to follow you;
  moving the map stops following. A cone shows which way you're heading.
- **What's here**: long-press the map (right-click on a computer) for the place's coordinates in
  sea style (tap to copy), distance and bearing from you, the chart's depth there, the seabed type
  (GTK), and the wind, gusts, waves and temperatures now and for the next 12 hours (Open-Meteo).
  When the chart-sample switch in Settings is on, a long press on the drawn chart still saves a sample.
- **Find a place**: the search button (or the / key) finds islands, bays and villages
  (OpenStreetMap), harbours, your pins and typed coordinates (decimal or degrees and minutes).
- **My pins**: save any place as a pin (fishing spot, anchorage, sauna, swimming, campfire, danger,
  view, home, or plain) with a name and a note. Kept on the NAS, so the phone and the computer
  share them; Layers › On every map has the switch and a GPX download for the plotter.

## 0.60.0

- **Then & now**: a new map type with old aerial photos and old maps. Pick Aerial photos or
  Old maps and slide through the years there is something for where you're looking:
  - Espoo's aerial photos from 1969 to 2026 (16 years) and its old guide maps,
  - Helsinki's aerial photos from 1932 on and its old maps back to the 1700s (Senate map 1870 …),
  - Vantaa's, and the Land Survey's old printed maps of all of Finland (1860s to 2020) where
    CSC's Paituli service draws them.
  "Compare with today" puts a divider on the map: the old picture on the left, today's on the
  right; drag it across. "Fade" lays the old picture over today's.
- **Building ages** (Layers › On every map): every building in Helsinki, Espoo, Vantaa and
  Kauniainen as a dot coloured by the year it was finished. Tap one for the year, its use,
  floors, facade and address (HSY's building register).
- **Property boundaries** and **property ids** from the Land Survey (from zoom 14 and 16), and
  the **seabed type** from GTK (mud, clay, sand, rock: where the anchor holds).
- On a phone the map type is now one button with a drop-down, so there's room for more types.
- A scale bar in nautical miles and metres.
- The map opens where you left it (if that was in the last 6 hours), else on the ships.
- All these layers come from one list on the NAS (mapsources.py), which reads each service's
  layer list once a day, so new years appear by themselves. Settings › Copy diagnostics lists
  what each service gave.

## 0.55.1

- Places to check: short brushes past the shore (under 150 m) are no longer listed, and
  stretches close together are joined, so the list holds the places that matter.
- The app has its own icon in the browser tab, and the browser's top bar takes the app's
  colour in light and dark mode.

## 0.55.0

- Automatic routes now list the **places to check yourself**, as the big chart plotter apps
  do: every stretch that passes close to the shore or a shoal, or over water where the chart
  only gives a depth range. Each has a small orange sign on the map and a row in the route
  panel with the reason; tap either to go there.
- Motor boats get **two routes to choose from**, as the sailboat already did: the
  **Sheltered** one (inside the islands, along fairways) and the **Direct** one. The other
  is drawn dashed in purple with the time it saves or costs and its miles of open water;
  tap it, or the Sheltered / Direct buttons, to take it.
- A rough **fuel estimate** for the route (litres, from a typical figure for each boat).
- New **Room from shore** choice for Automatic routes: Close (50 m), Normal (100 m) or Wide
  (200 m). It sets how far the route keeps from the shore and from shoals.
- New **Reverse** button in the route tool: the same route the other way. Automatic legs are
  planned again, because wind and shelter differ on the way back.
- The route tool looks tidier. What a route is made of is shown as short labels (boat and
  depth needed, miles on fairways and green boat routes, miles of open water, the wind it
  was planned for) instead of a long paragraph, and warnings sit in their own box.
- The route on the map is cleaner: one solid line with a white edge, a white middle line only
  on fairways, smaller turning dots that grow under the pointer, fewer of them, rounder
  distance labels, and a lighter weather band under the line.

## 0.54.1

- Automatic routes for the small boats now **prefer marked fairways much more**, and the
  green small-craft routes on the chart most of all: a Buster follows the green route even
  when that is a good deal further than a line of its own. Sheltered fairways win over
  open ones. The panel says how much of the route is along fairways and green routes.

## 0.54.0

- Automatic routes for the open boats and the cabin boat now **keep to the shelter of the
  islands**. Open water counts longer than water among islands, the more so the smaller the
  boat and the stronger the wind forecast for the hour you pick under Boating weather. The
  lee side of islands counts as sheltered, the windward side does not. The panel says which
  wind the route was planned for and how much of it lies open; pick another hour and the
  route is planned again for that hour's wind.
- Automatic routes **stay on a fairway** once they are on one: no more cutting a fairway's
  bend or running beside it. Turning points on a fairway sit on the fairway's own line.
- Smoother Automatic routes: fewer turning points, no small kinks in open water, and shoals
  of uncertain depth are given 100 m of room instead of being brushed past.
- Polish: the night sky note no longer covers the weather pill and the chart style switch;
  the map credits stay on one line on a computer too (tap to read them all) instead of
  running under the ship list; the small texts in the Stats tiles are no longer cut off.

## 0.53.0

- Route tool: pick your **boat** (Buster M, Buster XL, an 8 m aluminium cabin boat, or a
  35 ft sailboat with 1.9 m draught). The boat sets the depth it needs, its cruising speed
  and its own wind, gust and wave limits for Boating weather. Draught and speed can still
  be changed by hand.
- New route mode **Automatic**, next to Straight and Fairways: the app plans a way over
  water deep enough for the boat, on or off the marked fairways, round islands, rocks and
  shoals, keeping off the shore and slowing down in speed limit areas. Water where the
  chart only gives a depth range that may be too shallow (0–3 m for a small boat) is
  avoided where it can be, and drawn amber and dashed where the route does use it.
  Planning only: check the route on the chart.
- **Sailing routes from the wind forecast**: for the sailboat, Automatic works like race
  weather routing. It reads the wind hour by hour and works out the **Fastest** route and
  a **Comfortable** one (less beating, less strong wind and waves). Both are drawn, with
  the time each takes; tap the other one to take it. Beating stretches are dashed. Tap an
  hour in Boating weather to plan for leaving then.
- The route is now **coloured by the expected conditions**: a green, amber or red band
  under the line for the hour you picked in Boating weather.
- **Speed limit areas** are shown on the map while you plan a route (red dashed outline
  with the limit), and can be left on with a new switch in Layers.
- Long trips: Automatic plans well past 50 NM in one go (150 NM and more; the first plan of a long leg can take a minute), and the speed
  limits are checked on long routes too.
- "Boat and planning numbers" at the bottom of the route panel lists every number used.

## 0.52.0

- The sea ice layer no longer covers the islands: it is cut to the water, like the wave layer.
- Rain radar: frames now melt into each other while playing instead of jumping.
- Rain radar forecast: the time bar carries on two hours past the newest radar picture. FMI
  has no open radar forecast, so the app makes one by moving the newest picture on the way
  the rain has moved in the last quarter of an hour. The frames get fainter and softer the
  further ahead they are, and the time bar says "forecast". Showers that form or die are
  not foreseen.

## 0.51.1

- Nautical warnings could not be read ("404 Not Found"): they were removed from Fintraffic's
  Digitraffic this year and are now published by Traficom. They are read from there now.
  The popup also shows every detail the data carries under "All details".

## 0.51.0

- The inner route outlook now checks itself. Every chance it gives for a coming sailing is
  written down beforehand and marked right or wrong once the ship has passed. Stats shows
  the scorecard under the outlook: forecasts checked, inner passages called, false alarms,
  how it compares with each ship's usual share, month by month and by ship.
- It adapts with time: recent months count more when it learns, its percentages are
  corrected from the scorecard once 40 forecasts are checked, and the scorecard decides
  whether its chances are shown at all. Expect a few weeks before there is enough to see.

## 0.50.0

- **Terrain**: a fourth map type next to Map, Satellite and Chart, the Land Survey's
  topographic map (maastokartta) with contours, paths, cliffs and place names. Finland only.
- **Nautical warnings** (On the map › Warnings and waterways): Fintraffic's warnings to
  mariners, such as firing exercises, fairway works and marks missing or moved, as amber
  diamonds with their line or area dashed. Tap one for the text and how long it holds.
- **Sea weather warnings**: FMI's wind, wave and icing warnings for the sea areas, tinted
  yellow, orange or red. A warning for your own waters always shows as a warning sign with
  the wind speed in the conditions pill, and in full when you tap the pill.
- **Bridges, locks and canals**: Väylävirasto's opening bridges, locks and lock canals with
  clearance, width, length and depth where the data has them.
- **Speed limits on a planned route**: the route tool lists the speed limits the route runs
  through (km/h and knots, for how far), marks them on the route, and says about how many
  minutes they add at your speed.
- Saved routes can be downloaded as **GPX** for a plotter, and GPX routes or tracks can be
  imported (On the map › Routes).

## 0.49.0

- The panel opens faster: its own files are sent compressed (about 0.4 MB instead of 1.3)
  and kept by the browser until the next update, so a second open fetches none of them.
  Stats is sent compressed too, and the star catalogue only when the sky map is opened.
- **What's new**: after an update, a small card lists what changed since the version this
  browser last saw.
- Settings is shorter: each box folds, and only Alerts starts open. Which ones are open is
  remembered.
- What is switched on (layers, weather layers, Stats choices, boat size and speed for the
  route tool) is now kept on the NAS, so the phone and the desktop agree. The map type,
  the open tab and unsaved routes stay with each device.
- Settings › Troubleshooting › **Copy diagnostics**: a text report of the version, memory,
  every data source and the latest warnings, to paste when something looks wrong. Keys
  and passwords are left out.
- Alerts in Settings name your phone as Home Assistant does instead of showing only its
  entity id, and the first areas lose the "(from old setup)" in their names.
- Stats says "Loading the passages…" instead of opening blank, and offers to try again if
  they can't be loaded.
- The "Tonight" sky note no longer covers the open menu.

## 0.48.0

- Ferry Watch can now also run as its own container, outside Home Assistant, so tracking
  and stats carry on when the Home Assistant VM is down. Nothing changes for the app
  inside Home Assistant: this is a second way to run it, set up by hand (see "Running
  without Home Assistant" in the documentation).
- As its own container it reaches Home Assistant over the network for phone alerts, your
  phone's position and the ship entities, and can ask for a password.
- New, in both: a second way for alerts, through ntfy. When it is set up and Home
  Assistant doesn't answer, the alert goes out through ntfy instead (without checking
  where your phone is, which only Home Assistant knows). As an add-on this is off.

## 0.47.1

- Stats › Times past Porkkala: the "Show the lines on the map" link turns into "Hide the
  lines from the map" while they're shown, so the same link takes them off again (the
  "Passage lines shown" pill on the map still does too, and the link follows it).

## 0.47.0

- New **Ice chart** layer (Weather › On top): FMI's daily ice chart drawn on the map in
  the ice chart's colours, drift ice from very open (1-3/10, green) to very close
  (9-10/10, red) and grey for fast or consolidated ice, with the thickness in cm on the
  ice from zoom 7. It is cut to the sea like the other sea layers.
- Pick any day of this or last winter under its switch, or Newest / Last winter. Until
  this winter's ice comes, last winter's chart from late February is shown, and the
  panel says so.
- Tap the ice for its class, concentration and thickness.
- The chart is read from the Copernicus Marine Service's open map service (FMI's ice
  analysis as concentration and thickness), about 50 small requests for each day that's
  looked at. Each day is kept as two small pictures (the last 40 days kept).

## 0.46.0

- New weather layers: blue-green algae, from the Finnish Environment Institute's (SYKE) open
  data. Switch them on in the weather menu.
- "Blue-green algae (satellite)": SYKE's daily surface algae map from Sentinel-3 (the one
  behind TARKKA and vesi.fi), 300 m squares over the whole Baltic: pale yellow where algae
  are possible, orange probable, red certain, and a faint blue where the satellite saw clear
  sea (no colour means cloud). It's cut to the drawn chart's sea, on every map. Tap the sea
  for the class that day. The time bar steps through the days the satellite saw.
- "Blue-green algae (reports)": what people saw on the shore and out at sea, sent to SYKE
  through vesi.fi and Järviwiki, and SYKE's national monitoring sites (ringed dots): green
  none, yellow some, orange plenty, red very much. Each day shows that day's reports and
  the two before, the older ones fainter. Reports on lakes are left out. Tap a dot for
  when it was seen, by whom (site or person) and their note.
- Blooms come in summer: from October to May both layers show the last season (June to
  September), so last summer can be looked through now. The bar shows months and dates
  for them instead of clock times.

## 0.45.0

- Port times on the ship card: for each ship, the port it is in or just left, the next port
  and the one after, with when it arrived or left, and when it is due and leaves. Expected
  times are blue with a ≈ and a tag saying where they come from:
  - "port": what the ship's agent has announced to Helsinki, Mariehamn, Långnäs or Turku
    (Portnet port calls from Digitraffic, fetched every 10 minutes);
  - "usual": the ship's usual crossing time and stay, learnt from its own earlier trips
    (this is how Tallinn and Stockholm get times: Portnet only covers Finnish ports);
  - "AIS": the crew's own ETA, when it is close to the usual time.
  The berth (Olympia, Katajanokka, Länsisatama...) is shown when announced. The earlier
  trips are read once from the tracks already kept, so the usual times work from the first
  start; fleet ships learn theirs as they sail.
- Other ships' popups show their announced calls at Finnish ports too.
- Tapping a ship zooms to its track again (broken since 0.36.1), and passage replays fit
  the hour either side of the passage as meant.

## 0.44.0

- Stats: new "Inner route outlook" at the top. For each ferry sailing expected in the next
  48 hours it gives the chance of the inner route past Porkkala, with the wind, gusts and
  waves forecast for that time and what pushes the chance up or down (wind strength, wind
  direction, waves, ice, the ships' recent choices). The bar's mark is the ship's usual
  share that way.
- It's an experiment, and it says how well it does. A small model learns from your own
  passages and the weather at each one, and is tested as if it had been running all
  along: each day of the history is forecast only from what was known the midnight
  before, then scored against what the ships really did, next to the plain guess "the
  ship's usual share". "How good is it?" shows the result: inner passages caught, false
  alarms, and how often inner really followed when it said 0-10%, 10-25% and so on. If
  the model does worse than the usual share, the usual share is shown instead.
- The weather for past passages and for the forecast comes from the same place
  (Open-Meteo's hourly wind off Porkkala and its wave model, CC BY 4.0): two small
  requests every 3 hours, older days filled in once. The next sailings are read from each
  ship's rhythm; a ship under way uses its next-passage time.

## 0.43.0

- Boating weather in the route tool: each hour of the next two days scored good, okay or
  bad as a time to set off on the route, from the wind, gusts, waves, rain, visibility and
  daylight where the boat would be at each moment of the trip (at the speed in the panel).
  Pick the boat size (small open boat, small boat, cabin boat) for the limits. The line at
  the top gives the best windows; tap an hour for why, and the okay or bad stretches show
  as dots on the route. Saved routes get it when opened with Edit. The forecast is asked
  for along the route itself (FMI HARMONIE, Open-Meteo marine), so it's finer than the
  weather layers' grid; waves are counted lower among the islands, where the wave model
  sees only the sea outside.

## 0.42.0

- No-go seasons: bird and seal sanctuaries and reserves that are closed part of the year
  (no landing or no access) are drawn in red dashes with "No landing till 31 Jul" while
  they're closed, on the drawn chart from zoom 11 (and with "Highlight nature reserves" on,
  on any map from zoom 10). Tap one for its card: "Closed now: … till …" in red, or the
  dates it's closed every year and "open now".
- Seasons come from SYKE's register of Metsähallitus' movement restriction areas (the layer
  is looked up in SYKE's map service once a day and named in the log), and from
  OpenStreetMap: dated access rules, OpenSeaMap restricted areas for wildlife and dates
  written in a reserve's description ("Maihinnousukielto 1.4.–31.7.").
- Layers › Highlight nature reserves shows how many are closed now. Reserves are
  downloaded again once after the update.

## 0.41.0

- New Logbook tab: your own trips from the Garmin plotter. Save the track to a microSD card
  as GPX (Info › User Data › Data Transfer › Save to Card) and upload the file, several
  files, or a .zip of the card's Garmin folder. The plotter's one long active track is cut
  into trips where the boat lay still for 20 minutes or the log stopped; each shows the
  date, from and to (the nearest harbour), distance, time underway, average and top speed,
  and the depth and water temperature range when the sounder was on. Totals per year on
  top. Upload the same card as often as you like: only new stretches are added, and a trip
  that was half on an earlier card becomes whole.
- Tap a trip for a speed and depth profile, a name and note, or Show on map: the track is
  drawn coloured by speed (green dot where you left, red where you arrived); tap the line
  for the time, speed, depth and water temperature there. The pill at the top takes it off.
- Saved tracks (which Garmin keeps without times) are listed with their distance. ADM, FIT
  and sonar (.RSD) files are answered with what to do instead. Removing a trip keeps it out
  even if the same card is uploaded again. The logbook is in Home Assistant's backups.

## 0.40.0

- Waves, sea temperature and sea level are drawn only over the sea, on every map (Satellite
  too), instead of as a blocky box over the land. They're cut to the drawn chart's water:
  Traficom's depth areas, the Swedish and Estonian side's, Natural Earth's open sea, less
  the lakes. The add-on sends each chart tile's water alone (a few kB, at a zoom coarser
  than the map's), and the colours now reach every bay and harbour. The swell lines and the
  numbers keep to the water too, and a tap on the land gives no sea value. Where the chart
  is still downloading, the sea there stays clear until it comes.
- Weather stations: a station that doesn't measure the wind (only the air temperature)
  showed "NaN°". It now shows its air temperature in a grey tag (sea temperature and waves
  stay teal), and one with nothing to show isn't drawn.

## 0.39.3

- Ship photos from Wikimedia Commons and Wikidata showed only a strip of their top: the
  download kept just its first chunk. They're now read whole, and the cut-short ones are
  fetched again by themselves.

## 0.39.2

- Satellite view: zooming all the way in no longer turns the picture into grey "Map data
  not yet available" squares. Esri's imagery ends at zoom 17 or 18 in many places here;
  the view now asks Esri how deep its pictures go where you are and enlarges the last
  real one beyond that.

## 0.39.1

- Nature reserves whose outline in OpenStreetMap isn't closed (a missing piece or a gap
  between two pieces, as with the one round Västerlandet off Porkkala) are now highlighted
  too: the open pieces are joined end to nearest end and closed. Before, they showed only
  as the chart's dashed border and couldn't be tapped. The reserves are downloaded again
  once after the update. Any that still can't be filled are named in the log.

## 0.39.0

- Drawn chart, zoom 8 (the middle overview zoom) is made the way zoom 7 is: from zoom 9's
  tiles, each halved into its quarter. The squares there are gone: in the Archipelago
  Sea zoom 8 showed whole chart blocks white or light blue (zoom 9, from the same data,
  was right). It also shows what zoom 7 does: the lighthouses but not every sector light,
  and only the bigger contours, so it is no longer more cluttered than both zooms beside it.
- Zooms 10 and 11: lit buoys and beacons that crowd each other (along a fairway, round a
  harbour) are thinned to one in each small square of the map, the most important one,
  and they give way to a lighthouse or sector light right beside them. A lone lit buoy
  out at sea stays, and from zoom 12 every lit mark shows as before.
- Zooms 10-12 leave out the smallest contour rings round single shoals (zoom 10 under
  about 12 px across, 11 under 7 px, 12 under 5 px). The light blue still shows every
  shoal under 10 m, and from zoom 13 every contour is drawn.

## 0.38.0

- Nature reserves: on the drawn chart (zoom 11 and in, where their green dashed borders
  show) tap inside a reserve or national park to fill it with green and see its card: names
  in Finnish and Swedish, what kind of area it is, size, year protected, who manages it,
  access or landing restrictions, register id, and links (its website, luontoon.fi for
  state areas, Wikipedia, Wikidata, OpenStreetMap) plus "Show all of it". Where areas
  overlap the card lists the others to switch to. Tap again (or elsewhere) to clear it.
  Buoys, lights and wrecks still win the tap.
- Layers › "Highlight nature reserves" tints and names every reserve in view from zoom 10,
  on any map.
- From OpenStreetMap (Finland's reserves there come from SYKE's register), downloaded per
  area of about 22 km when first looked at and kept two weeks; left out of backups.

## 0.37.1

- Satellite view: Esri's satellite images again by default. The Finnish and Estonian
  aerial photos from 0.35.0 are now a switch, Layers › On the satellite view › Aerial
  photos (Finland, Estonia), off unless you turn it on.

## 0.37.0

- Sunset & sunrise worked out properly: besides the high and middle cloud to light up
  (now over you and in the part of the sky towards the sun), it checks the light's way
  in. The reddest light skims low over the earth 80-450 km towards the sun before it
  reaches the clouds, so low cloud there turns the sky grey. Also new: each place's
  own sunset minute (between the model's hours), haze and fog, a middle-level deck
  that reaches the horizon, and softer handling of a passing shower.
- Tap the map for why: "Great sunset · 75/100", when it sets or rises there and when
  the colours are best (until the sun is 3.5° down), what makes or spoils it, and the
  other sunsets and sunrises coming up at that place. The legend reads dull to fiery,
  and the panel gives the score at the map's centre.
- Zoomed in: the open-view spots check 10 km out in five directions 16° either side of
  the sun (was 6 km in three), show a wedge the way to look, and tapping any place on
  land tells its view (open, horizon height, water that way, height).
- The weather model now reaches from southern Sweden and Latvia to Karelia
  (1287 points, 21 requests a run; the Open-Meteo fallback uses every other point).

## 0.36.4

- Stats › Times past Porkkala now times every passage at one fixed place per route, to the
  second between two position reports. Inner-route passages are timed where the ship goes
  between Utterböte and Östra Styrskär off the Porkkala cape; outer-route passages where
  the ship crosses 24.40° E (between 59.55° and 60.15° N). An inner sailing that misses
  that gap is timed at 24.40° E instead. The Time view and the usual times use these too.
  Before, an inner passage was timed where it first crossed your inner-route line, up to
  a quarter of an hour away, so inner dots looked early.
- Passages from the last 60 days are re-timed from the stored tracks once after the
  update; older ones keep their own time.
- "Show the lines on the map" under Times past Porkkala zooms to both places and labels
  them (your inner-route lines are shown too); the "Passage lines shown" pill hides them.

## 0.36.3

- Ship photos: Wikimedia Commons is also searched for files that mention the ship's IMO
  number (many aren't in an "IMO" category), and ships that found nothing are tried again.
- When there's no free photo, the other-ship popup says so with a link to the ship's
  VesselFinder page (their photos are theirs and can't be copied into the app), or says
  the lookup failed and why. Lookup failures are also written to the log.

## 0.36.2

- The "Other ships" switch (every ship on AIS) is now also at the end of the Ships tab,
  under All ships, not only in Layers › Traffic. Its count updates while the menu is open.

## 0.36.1

- Passage replays from Stats show the whole trip the passage was part of, from leaving
  port to the next port (Mariehamn or Helsinki for the Stockholm ferries, at most 18
  hours either side), not just the hour before and after. The map still opens on the
  stretch around the passage; zoom out for the rest, and Play runs the whole trip.

## 0.36.0

- Weather panel in the style of Windy: one colour layer at a time from a row of chips,
  with a colour legend on the map, a darker time bar with the days marked, and **tap
  the map for the value there**. New colour layers: Temperature, Wind gusts, Clouds
  (low, middle, high on tap), Rain and snow, Fog and visibility, Waves (with moving
  swell lines), Sea temperature, Sea level, Northern lights and Light pollution. Wind
  is now a colour layer too, with its moving lines on top. Pressure lines (isobars
  with highs and lows) and lightning go on top of any of them.
- The forecast layers share one run of FMI's HARMONIE model over the whole Baltic
  (Open-Meteo if FMI is down), stored an hour per file so memory stays low; waves, sea
  temperature and sea level come from Open-Meteo's marine forecast; lightning from FMI
  (last hour); northern lights from NOAA's aurora nowcast with the dark and the clouds
  taken into account, and tonight's Kp forecast in words.
- Light pollution from the Light Pollution Atlas 2025, with the zone and sky brightness
  (mag/arcsec²) wherever you tap. Downloaded once (about 1 MB), kept as a 9 MB file on the NAS.
- Sunset & sunrise: how colourful each of the next two days' sunsets and sunrises is
  likely to be, from the clouds overhead and towards the sun. Zoomed in, the best spots
  on land with an open view that way (from the terrain's height and what's around).
- Night sky: a star map for where your phone was last seen or the map's centre, with
  the planets, the Moon's phase and meteor showers, played through the night or a night
  forward and back; a list of what's worth seeing tonight; and a small note on the map
  (not on the phone) when there's something special and the clouds allow.

## 0.35.0

- Sharper Satellite view: from zoom 11 in, Finland (incl. Åland) shows the Land Survey's
  own aerial photos (0.5 m per pixel, taken in summer, renewed every three years), and
  Estonia shows Maa-amet's. Elsewhere, and where those have no picture (open sea), Esri's
  imagery shows as before. The NAS fetches the photos and keeps a copy (up to 400 MB,
  left out of backups). The Finnish photos come through Kapsi's free service with no key;
  if Kapsi is down, the Land Survey's own tiles are used with your API key (those stop at
  zoom 16). Settings › Data sources lists a photo service only while it's failing.

## 0.34.0

- Route tool: drag the automatic route onto another fairway and it goes that way. While
  you drag a dot on the line, the fairways deep enough for your draught glow faintly and
  the dot snaps onto one when it comes near (a ring shows where). Let go there and the
  route is planned again through that point, along that fairway; the point stays as a
  small diamond you can drag on or remove. Let go anywhere else and it's a bend off the
  fairways, as before. Works with a finger and with a mouse (hold Shift or Alt for a bend
  right next to a fairway). Snapping works from zoom 11.
- Fairway legs from a bend or a via point keep to the fairway they start on, instead of
  cutting straight across to another one nearby.
- Saved routes keep their via points.

## 0.33.0

- Other ships now show zoomed out too, down to all of Finland (was only from zoom 8,
  within 60 km). Wide views share one snapshot of every ship Digitraffic has, kept 30 s;
  marks get smaller further out. Costs a few MB on the server only while it's switched on.
- Photos for many more ships: besides Wikipedia, photos are looked up on Wikimedia Commons
  and Wikidata by the ship's IMO number, so the exact ship (fleet ships, cruise ships,
  cargo ships, tugs...). Tapping another ship shows its photo too when there is one; those
  are kept for the newest 300 ships and left out of backups. Ships that found nothing
  before are tried again once.
- The ship card and the other-ship popup link to VesselFinder and MarineTraffic.

## 0.32.1

- The alert areas (the inner-route lines and your phone's area) are no longer drawn on
  the map all the time. They show while you edit them, or when you ask to check them:
  Settings › Alerts › Show on map, or tap an area's name there to go to it. A small
  "Alert areas shown" pill under the conditions hides them again.

## 0.32.0

More in Stats, under the ship list (for the ships and direction chosen above):

- Highlights: days since the last inner passage (which ship, which way), the longest wait
  for one so far (with a bar showing how far the current wait has got), the busiest day
  for the inner route, and the fastest passage past Porkkala against the usual speed.
- In wind like now: how often ships took the inner route in wind like the wind at
  Mäkiluoto right now (same direction give or take 35°, within 3 m/s), against how often
  they did overall. It's what happened before, not a forecast, and it says so when there
  are too few passages to tell.
- Times past Porkkala: for each ship and direction, a strip with a dot for every passage
  in the last 60 days, the inner ones ringed in orange, the usual time marked and the
  latest one big, plus its usual speed and how late or early the latest was.
- The year at a glance: a square for every day, purple for outer route only, orange
  (darker for more) for days with inner passages. Tap a day to see its passages. On a
  phone it scrolls sideways and starts at the latest weeks.
- Passages now carry their speed in the stats data.

## 0.31.4

- Home Assistant backups are much smaller: they now leave out the drawn chart, the map
  tile caches and the weather overlays (together 1 to 2 GB, all downloaded again by
  themselves). Ship tracks, passages and stats, areas, settings, ship photos and the
  Land Survey key are still in every backup. After restoring a backup the drawn chart
  fills in again over about a day, zoomed-out first.

## 0.31.3

- Fixes the grid on the zoomed-out drawn chart, mostly on a computer screen: the thin
  line that hides the seams between neighbouring depth areas was only a third of a
  pixel there, so in the archipelago's thousands of small areas the seams let a grey
  speckle through, and the chart blocks' edges (where the pieces overlap instead) stood
  out as a light grid. That line is now always at least one screen pixel wide.

## 0.31.2

- Fixes the drawn chart showing tiles the phone kept from before an update (so 0.31.1's
  extra depth contours didn't show): in the first moments after the panel opens, before
  it knows the chart's version, tiles are now always fetched fresh, and nothing kept
  from then is used again.
- Note: Traficom's open data has extra depth contours only at 15 m and 30 m, so those
  are the faint lines you'll see. The official chart's many other contours come from
  Traficom's electronic chart cells, which aren't open data.

## 0.31.1

- More depth contours on the drawn chart up close: from zoom 14, the depth contours the
  paper chart leaves out (Traficom's data has many more than 3, 6, 10 and 20 m) are
  drawn as faint thin lines under the usual ones, as on the official chart. Switch them
  off with **More depth contours** under Layers → On the chart.

## 0.31.0

- The drawn chart is drawn in the background on the phone's spare cores (several tiles
  at once), so pinching and panning stay smooth while new tiles are drawn. Falls back to
  drawing on the page where the browser can't.
- Tiles are kept on the phone (up to about 150 MB of its storage): an area you've looked
  at before opens straight from the phone, even after closing the app, without asking
  Home Assistant. A tile older than a day still shows at once and is checked behind it.
- While pinching, the next zoom's tiles are asked for as soon as it's reached, not after
  your fingers lift; tiles show at once instead of fading in; two zooms out are fetched
  ahead too, and up to 24 MB of tiles kept in memory (was 12).

## 0.30.0

- Snappier drawn chart when zooming and panning:
  - While new tiles load, the chart from before the zoom stays on screen (stretched)
    instead of going blank; a tile whose area is still downloading is asked for again
    after 0.7 s (was 2.5 s).
  - After each move, the tiles round the view, the view one zoom out and the middle one
    zoom in are fetched ahead (their data only, at most about 12 MB kept in the browser),
    so the next pan or zoom draws at once instead of asking Home Assistant again.
  - On phones, tiles are now asked for while your finger is still panning, not only after
    it lifts.
  - On the NAS, tiles already made are read on a thread of their own, a tile that only
    needs cutting from data on disk is waited for instead of answered "not yet", and the
    background chart downloads pause while you're using the map.
- Fixes town and sea names in the wrong place on the zoomed-out drawn chart (Kotka, Salo,
  Hamina, Kokkola, Tornio, Pohjanlahti... all over the lakes): villages, houses and lake
  bays with those names were taken for the towns and seas. Those names now show zoomed
  out only where the real town or sea is.

## 0.29.0

- Route tool: easier to leave the fairway where you want. Pulling the route no longer
  plans it again round the fairways: drag any dot on the line and only that bit moves.
  - Each fairway turn is a filled dot to drag; the hollow dot halfway along each piece
    pulls out a new bend.
  - **Straight from here to…** (tap a stop, a dot or the line): then tap where to rejoin
    the route, and the stretch between becomes one straight line, cutting out a loop
    round an island.
  - Tap a leg for **Along the fairways** to plan it along the fairways again, or
    **Straight line**.
- The panel lists legs between your own numbered stops (fairway, straight or own line);
  bends aren't numbered. Saved routes keep their bends.
- A fairway leg whose chart areas are still downloading is planned again by itself a
  little later.

## 0.28.0

- Route tool: a **Straight / Along fairways** switch at the top of the panel replaces the
  Auto button. With Along fairways, tap the start and the end and the leg is planned
  along the marked fairways right away; each further tap adds another fairway leg.
- Easy to change part of the route: drag the dot halfway along a leg to pull the route
  through a new point there, or tap a leg (on the map or in the panel) to make it
  straight, follow the fairways again, add a point, or turn its turns into points you can
  move. Only the legs you touch are planned again, so stretches you moved off the
  fairways stay put.
- Find a harbour by name (magnifier button) to start or end the route there.
- Saved routes keep which legs follow the fairways, so Edit opens them as drawn. Routes
  can have up to 500 points (was 200).
- Tapping a route point now opens a small menu with Remove, instead of removing it
  straight away.

## 0.27.2

- Lit buoys, spar buoys and other lit marks now show on the drawn chart from zoom 10
  (they waited for zoom 12), so a lone lit buoy out at sea is there when you zoom out, as
  on the official chart. Lighthouses and sector lights still show furthest out; unlit
  marks from zoom 13.

## 0.27.1

- Fixes the zoomed-out drawn chart looking griddy: a fine grey grid showed all over the
  shallows, from thin seams where neighbouring depth areas meet along straight edges.
  Those edges now get the same seam cover as the others; only the edges where an area
  was cut to its chart block are left alone, and there the next block's area overlaps.
- At zoom 10 the depth contours are thinned out as further out (no rings round single
  shoals), and a little more at zoom 9.
- The base map's sea is drawn from its own shapes, so no thin line can show across the
  land where its pieces meet.

## 0.27.0

- The drawn chart now covers all of Finland and is drawn at every zoom, down to the
  whole country on one screen. The scanned overview chart no longer shows under it when
  zoomed out.
- Zoomed out, the chart looks like a small-scale chart: fewer depth contours (no rings
  round every single shoal), smoothed, deeper ones only as you zoom further out, and only
  the major lights and the seas' names.
- Where the chart has no data yet, or none at all (inland), the land, islands and lakes
  are drawn from Natural Earth's world map. So there are no tan squares round the areas
  already downloaded, no other map showing through, and the lakes are blue.
- **Keep chart on the NAS** now downloads all Finnish waters: the Gulf of Finland first
  (what was kept before), then the Archipelago Sea and Åland, the Bothnian Sea, the Bay of
  Bothnia and the charted lakes, 2,645 areas in all. It first fetches what the zoomed-out
  chart needs everywhere, so the whole country fills in within hours, then the detail. The
  first full download takes a day or so; the chart works meanwhile.
- Zooming out stays quick: the zoomed-out tiles are made in the background as areas come
  in and kept on the NAS (about 10 MB for all of Finland), and sent as they are. More
  disk for drawn tiles you've viewed (512 MB, was 64 MB); RAM use is unchanged.
- Aid-to-navigation faults, the wind forecast and rescue aircraft now cover the whole
  coast too, not just the Gulf of Finland.

## 0.26.8

- Fixes the made-up islands still left out at sea on the drawn chart (off Bogskär, south
  of Åland). Out there Traficom's data sometimes has a deep area with a hole for a shoal
  but not the shoal's own, shallower area, and no depth contours either, so nothing
  covered the hole and the chart drew it as an island. Now a place is only land when the
  water round it starts at the surface, as it does along every real shore. The rest is
  drawn as deep water; the soundings there still give the depth.

## 0.26.7

- Fixes made-up land out at sea on the drawn chart (the tan strips and patches south of
  Ekenäs). Traficom's depth areas stop short of the Finnish sea border in places, and
  everything they didn't cover was painted as land. Now only real land is: islands, the
  shore along the shallow-water band, and the mainland (checked against Natural Earth's
  world map). Where the depths stop, the sea is drawn as plain deep water, without the
  black coastline that used to run along the edge.
- Areas out at sea where Traficom has no depths at all are drawn as deep water too, where
  they used to stay empty (showing the background map through the chart).
- Fixes areas that never got a chart at all (empty squares, many in the Archipelago Sea):
  a depth area too big to download in one go was meant to be read in parts since 0.18.1,
  but a mix-up between two settings of the same name made the app refuse every such
  area. Those areas download now; each is a big download, so they take a while the
  first time.

## 0.26.6

- Fixes the drawn chart staying blank after the 0.26.4 update. Each area waited for its new
  OpenStreetMap layers (cables, nature reserves) and the new Traficom rocks before it was
  drawn, and OpenStreetMap's server was full. Now only the depths are ever waited for:
  everything else is drawn from what's already on the NAS while newer data downloads, and
  layers that haven't come yet are added when they do (the panel asks for those tiles
  again after 10 s, 30 s, 1.5 min and 5 min).
- A wait for OpenStreetMap no longer holds up the other chart downloads, and when its
  server says it's full the app leaves it alone for a while.
- An OpenStreetMap failure no longer shows up as Traficom failing under Data sources.

## 0.26.5

- Submarine cables are drawn as on the paper chart (Sailmate): a thinner, pinker magenta
  line with longer, smoother waves, each a little longer than a depth figure is high.
- A cable no longer breaks or jumps where it crosses from one map tile to the next.

## 0.26.4

- Boat routes are a thin solid line, as on the paper chart (they were dashed).
- The number along a fairway is its navigable depth where Väylä gives one ("(1,8)" as on
  the paper chart), otherwise the design draught as before. The fairway data is fetched
  again once for this.
- Submarine cables and pipelines from OpenStreetMap, while Traficom hasn't published its
  own. When Traficom does, the app switches to theirs by itself.
- Nature reserves' borders as a green dashed line, from OpenStreetMap.
- Both come through the same OpenStreetMap service as the Swedish and Estonian side, a
  request per area the first time it's looked at, kept for a month.

## 0.26.3

- Masts and chimneys show their height as the paper chart does: the top above the sea.
  The Land Survey gives the structure's own height in millimetres (Husö's mast came out as
  61000); it's now metres, plus the ground under it from the nearest land contour, so
  Husö reads about (84) like the paper chart. Good to within a contour step (5 m or less).
- Rocks from Traficom's own chart data are added to the Land Survey's, where Traficom
  publishes them. The Land Survey misses some rocks the paper chart has, mostly ones found
  by depth surveys out in open water. A rock both have is drawn once.

## 0.26.2

- Rocks no longer pile up when zoomed out (up to zoom 14): rocks close together are drawn
  as one cluster sign, standing on one of them and showing a rock above water if there is
  one. No place with rocks is left without a sign; small rock clusters that used to vanish
  when zooming out now keep theirs. From zoom 15 every rock is drawn.
- All light symbols are see-through: flares, sector arcs, rings and wedges, so lines,
  marks and depths under them show.

## 0.26.1

- Sector wedges are see-through yellow, so the lines, depths and contours under them show,
  as on the paper chart.
- A wedge's edges are thin dotted lines that go on about a third past the yellow, with
  its W at the yellow's end.
- Wedges no longer overlap: of two that would meet, the one meeting the other nearer its
  own end stops short of it. Dotted edges stop short of another wedge too.

## 0.26.0

The rest of the UI review (items 19 to 30).

- Ships tab: tap one of your ships to find it on the map. Each has a bell to turn its
  alerts on or off, and Remove sits behind ⋯ so it isn't tapped by mistake. Search results
  say what Follow (map only) and Add (alerts and stats) mean. Fleets moved here from
  Layers, and each folds open to list its ships.
- Layers: one line per layer with its switch; the explanation is behind ⓘ. A map key at
  the bottom explains the lines, dots and colours on the map.
- Settings:
  - Alerts are in one box: where they go, whether only while your phone is in your area,
    the last alert sent, your areas with Edit, and a bell per ship. A link opens the
    app's configuration in Home Assistant.
  - A Data sources list shows each source with a green, red or grey dot: ship positions,
    Home Assistant, FMI, the weather overlays, aircraft and each chart provider.
  - Memory is a bar by part with the peak marked; tap it for the numbers.
  - Downloading the chart for the NAS shows a progress bar.
- Dates are written the same way everywhere, 24-hour: "Thu 30 Oct, 07:34".
- The ship card has a bell for that ship's alerts and a Stats link that opens Stats for
  that ship alone.
- On a computer: Esc closes the side panel or the card, and the left and right arrow
  keys step through the Stats bars, or the days once a day is picked.

## 0.25.1

- Sector lights' narrow white sectors (the yellow wedges) are now all about one length,
  about 1 km, as on the paper chart. A wedge is shorter only where its fairway turns off
  sooner. They no longer try to follow the fairway's width.
- Each wedge has a thin dark edge and its W at the far end, as on the paper chart, instead
  of a W at the arc.

## 0.25.0

The menu and the Stats tab rebuilt (items 1 to 18 and 31 of the UI review).

- On a computer the menu is a panel down the right side and the map stays usable beside
  it. On the phone it's a sheet of fixed height from the bottom: drag it down by the
  handle or tabs, or tap the map above it, to close it.
- The tabs are Ships, Stats, Layers and Settings, with icons. Each tab keeps its own
  scroll position.
- Weather has its own button on the map, next to the ruler. It opens a panel with big
  switches for sea conditions, weather stations, sea ice, rain radar and wind forecast,
  each with its opacity slider. The button lights up while weather is drawn on the map.
  Weather is no longer in Layers.
- Stats:
  - Four tiles at the top: this week, this month, this year and the inner share of the
    last 30 days, each compared with the same stretch of the period before.
  - Ship chips double as the colour key; tap one to leave that ship out. Below them you
    can pick both ways, to Helsinki or to Stockholm. These filters apply to everything in
    the tab and are remembered.
  - A switch between inner passages and inner share (the percentage of passages that
    took the inner route).
  - Year, Month, Week, Weekday and Time views on one row. Year only shows once there are
    two years of data.
  - The Time view replaces Hours. It has a strip for each direction in 10-minute steps,
    zoomed to the hours the ferries actually pass, with the usual time marked.
  - The chart is taller, with bigger labels and grid lines with numbers. On a computer,
    hovering a bar shows the split by ship. On a computer, Stats widens the panel to two
    columns.
  - Ship rows are two lines (inner count and share, then usual times). Tap a row to count
    only that ship, and tap it again for all of them.
  - The passage list follows what you've picked (bar, day, ships, direction). It's
    grouped under day headings with one line per passage: time, ship, Inner/Outer,
    direction, wind, and a bell if an alert went out. "Show more" adds 20 at a time.
  - The weather comparison is folded under "Does the weather matter?". It only shows
    when the selection has at least 20 passages.
  - The month calendar has arrows to the months either side.
  - Aircraft history now sits at the bottom of Stats.
  - CSV download of this selection or of everything.
- Dates read "Thu 30 Oct" with 24-hour times.

## 0.24.2

White sector wedges end where they stop being useful, not at the end of the fairway leg.

- A wedge now ends where it gets wider than the fairway's area, which is where its edges
  reach the buoys and staying in the white no longer keeps you between the marks. It also
  ends sooner if the fairway turns out of it or leaves its area.
- Where there's no fairway area to go by it stays short (about 800 m), and it's never
  longer than about 1.6 km or shorter than about 400 m.
- The chart's tiles are drawn again once after the update.

## 0.24.1

Sector lights and all-round lights drawn more like Sailmate's paper chart, from your
Porkkala and Barösund screenshots.

- A sector light's narrow white sector is a long yellow wedge, not a short flare.
  It reaches as far as the fairway it leads along: out to where the fairway's line turns
  out of the sector, so you can see a buoy sitting on its edge (at most about 2 km; about
  1 km when no fairway runs inside it). It's drawn under the lines and marks, from zoom 13.
- A sector light on a leading line (like Träsköklobb alempi) gets that wedge along the line
  instead of the flare.
- All-round lights (Toppholm, Högholmen, Svartö Höganäs and the like) are a ring in their
  light's colour with its letter above, as lighthouses already were, instead of a flare.
  Leading marks and lit buoys keep their flares.
- The chart's tiles are drawn again once after the update.

## 0.24.0

The drawn chart's land, the green boat route and a tidier menu, from your phone screenshots.

- Buildings are drawn at their true size and shape: from zoom 14 by their outline (houses
  dark like the paper chart's, big buildings lighter with a dark edge), at zoom 13 as small
  squares of the same area. Before, every house was a black square of the same few pixels
  at every zoom, which turned towns black. The Land Survey part with the buildings is
  downloaded again once after the update; until it arrives the old squares are drawn to
  scale.
- Land contours: the Land Survey gives their heights in millimetres, so the chart never
  noticed that 5000 was 5 m and drew every contour at every zoom, labelled "5000". Now
  zoom 12 shows every 20 m, 13 every 10 m, 14 every 5 m and closer in all of them, in a
  fainter brown, with labels in metres. The land is light again.
- The small-craft trunk route's green band is Sailmate's softer green instead of the
  bright one.
- Soundings from zoom 11, one every 60 pixels or so, like Sailmate (card T8).
- Menu › On the map is grouped into Weather, On the chart and Traffic, and each switch's
  explanation folds to two lines (tap it to read it all). A source that can't be reached
  still shows its whole message.
- Settings is in four boxes: Alerts, Drawn chart, Troubleshooting and About. A saved Land
  Survey key folds away behind "Change", and the data sources fold under About.
- Alert areas are edited from Settings › Alerts › Edit alert areas; the button for them
  left the top bar (it shows there only while you edit, to finish).
- The menu's tabs stay at the top while you scroll it.
- The credit line at the bottom starts with the drawn chart's own sources.
- The chart tiles are cut again once after the update (tile version 18).

## 0.23.1

Even traffic lanes when zoomed out (card T7).

- At zooms 8 to 10 the traffic separation lanes and zones had darker vertical and
  horizontal strips where two chart blocks meet: each block keeps a
  lane a little past its own edge, and both copies were tinted on top of each other. Each
  block's copy is now cut at the block's edge, so the tint is even all along the lane.
- The lane arrows are placed over the whole lane, not once per block, so one can sit
  across a block edge and none is drawn twice.
- The chart tiles are cut again once after the update (tile version 17).

## 0.23.0

The wind forecast over the map (card T5).

- New switch "Wind forecast" under Menu › On the map. It shows FMI's HARMONIE forecast
  for the Gulf of Finland, from Hanko and the Estonian islands to Vyborg Bay, for the
  next 48 hours: an arrow every 30 km or so pointing where the wind blows, coloured by
  speed like the weather stations (the number beside it from zoom 9, the gust in
  brackets from zoom 10), with fewer arrows when zoomed out.
- Moving wind lines follow the wind between the arrows, coloured the same way, at 30
  frames a second. They pause while you pan or zoom and while the page is hidden, and
  "Moving wind lines" under the switch turns them off. The opacity slider works on both.
- The time bar steps through the forecast hours; play runs through the two days.
- One forecast is fetched at most every 3 hours, only while the switch is on, and kept
  on the NAS as a 100 KB file. Memory: about 3 MB more while it is in use, nothing once
  the panel closes.
- When the weather stations have been read, Settings › Troubleshooting says how far the
  forecast is from their latest readings, so you can see that the arrows agree.
- If FMI is down it shows with the switch and in Settings, and nothing else is affected.
- In the simulator the wind switch replaces "Wind forecast (test)", with made-up FMI
  answers that roughly follow the simulated stations.

## 0.22.0

The rain radar over the map (card T4).

- New switch "Rain radar" under Menu › On the map. It shows FMI's Finnish radar composite
  for the last hour in 5-minute frames, at 70% opacity to start with. It opens on the
  newest frame; press play on the time bar and the hour plays at two frames a second.
- It uses FMI's new radar layer (radar_finland_cappi_dbzh), which replaces the old ones
  FMI retires in November 2026. From October to April it uses FMI's winter colours, which
  show light snow; in summer the summer colours.
- Frames are kept on the NAS for 6 hours and removed from the disk within half an hour
  after that, whether or not anyone is looking. If FMI is down it shows with the switch
  and in Settings, and nothing else is affected.
- In the simulator the radar switch replaces "Rain (test)", with drawn rain cells.

## 0.21.0

The Baltic sea ice chart over the map (card T3).

- New switch "Sea ice" under Menu › On the map, from November to May. It shows FMI's
  daily ice concentration chart from Copernicus Marine, blue for thin cover to white for
  solid ice, at 60% opacity to start with. It opens on the newest day; the time bar
  steps back through the last two weeks.
- Days are kept on the NAS for 15 days in the overlay cache. If the service is down it
  shows with the switch and in Settings, and nothing else is affected.
- In the simulator the ice switch is there all year, with drawn ice.

## 0.20.0

The groundwork for weather layers over the map (card T2). Nothing new shows on your
map yet: the sea ice chart, rain radar and wind forecast plug into this next, each
as a small step.

- Each weather layer gets a switch under Menu › On the map, with an opacity slider
  once it's on. Both are remembered by each phone or browser on its own.
- A time bar above the ship chips plays, pauses and steps through a layer's frames,
  or you drag it to a time. It starts at the newest frame and keeps to the newest as
  new ones arrive. With several layers on, it steps through all their times and each
  shows its own frame for that moment. The next frame loads out of sight while one
  is showing, so playing doesn't flicker; a slow connection makes it wait rather than
  skip. The bar gives way while a ship card, a replay or the area editor is open.
- On the NAS, layer pictures are kept in a cache of their own (up to 80 MB, apart
  from the chart's), each layer for as long as it says: radar frames for hours, not
  the chart's month, and then removed from the disk. Only the layers switched on are
  ever fetched, and only while the panel is open.
- A layer whose source can't be reached is logged once, says so under its switch and
  in Settings, and is tried again a few minutes later; the rest of the app carries on.
- Memory in the simulator: unchanged with the layers off (62 MB with the panel open,
  as before); 3 to 4 MB more with two test layers playing.
- Settings: switching off the Swedish and Estonian side saves about 5 to 10 MB since
  0.19.0, not 40 MB; the text says so now.

## 0.19.1

- Drawn chart: tiles are sharp again, drawn at your screen's full pixel density as
  before 0.19.0. The other speed and memory changes of 0.19.0 stay. In the
  panning test that's 55 frames a second with 8 stutters (0.18.1: 54 and 18;
  0.19.0: 60 and none), and the phone's browser holds about 70 MB of chart
  pictures again instead of 37 MB. The NAS side is unchanged.

## 0.19.0

Performance and memory (card T11). Measured in the simulator with the Swedish and
Estonian side on, going through Porkkala at zooms 8 to 15, Tallinn, Åland, Stats and
the aircraft history:

| | Before | After |
| --- | --- | --- |
| Most memory while a new area fills in | 126 MB | 91 MB |
| Memory after those views, area seen before | 89 MB | 66 MB |
| Panning on a phone-sized screen | 54 frames/s, 18 stutters | 60 frames/s, none |
| Chart pictures held by the phone's browser | 70 MB | 37 MB |

- Settings now says where the memory goes: the chart, the foreign depth model, the
  database, ships, aircraft, and the program itself (Python and its libraries, most
  of it), and the most it has used since it started.
- The chart's parsing, building and cutting now share two worker threads instead of
  up to six. Python only runs one at a time anyway, so it's as fast, but fewer areas
  are half built at once, and their memory peaks no longer stack.
- Drawn chart tiles you've seen are kept on the NAS (up to 64 MB), so a view seen
  before is sent straight from disk, already compressed, without reading its chart
  areas into memory or drawing the tile again. A tile is drawn again once an area
  under it is downloaded again.
- The depth model for the Swedish and Estonian side is only kept in memory while
  areas are built from it (and half a minute after).
- The picture library (Pillow, about 4 MB) is only loaded when an alert picture is
  drawn. The database is held to 2 MB of cache and 8 MB in all, sorting on disk.
- Panel: chart tiles are drawn at twice the screen's pixel size at most (your S22's
  screen is three times): under half the pixels to draw and keep, barely softer. The
  chart's lettering is only placed again when a pan has ended. While the panel is
  hidden (phone locked, another app) it stops asking for updates, and after a minute
  closes its live connection, so the NAS stops fetching weather, your phone's
  position and aircraft for it; it catches up as soon as you look again.
- Clock times in the panel are formatted with one shared formatter (making a new one
  for every time shown was the panel's busiest function while ships moved).

These are simulator numbers on a PC (glibc). Home Assistant's add-ons run on Alpine
(musl), which hands freed memory back more readily, so the NAS starts lower: there
the gain is smaller (about 5 MB at the peak in a musl-like test run, 7 MB after the
views). The new line in Settings shows the real split on your NAS.

## 0.18.1

Fixes from the NAS log of 23 to 25 October:

- Drawn chart, Archipelago Sea and Åland: about 25 areas there never got a
  chart, because a single Traficom depth area (the open water around
  thousands of islands) is more than 4 MB on its own. Such an area is now
  read piece by piece, keeping only the parts that reach into the area being
  drawn, so it no longer needs the whole thing in memory.
- Land Survey (lakes, rocks, names, land detail): your NAS hasn't been able
  to connect to it at all since 23 October. Ferry Watch now asks again after
  a quarter of an hour, then half an hour, and so on up to every 6 hours,
  instead of three times in a row every hour, and says so in the log.
- Water traffic signs: when Väylä's server is busy (it answered a burst of
  requests with "403 Forbidden"), the request is tried again after a short
  pause instead of waiting an hour.
- Swedish and Estonian side: OpenStreetMap's "502 Gateway Timeout" (server
  at capacity) is asked again once a little later, like its other busy
  answers.
- Submarine cables: Traficom doesn't publish them yet (its open data entry
  says "not available for now"), so none show. They'll appear on their own
  once Traficom adds them.

## 0.18.0

- Drawn chart, Swedish and Estonian side: the shallows are now the same
  blues as on the Finnish chart, without the grey speckle. The depth model
  is smoothed first, specks smaller than the model can really show are left
  out, and the depth bands are painted one over the other so no thin gaps
  open between them (each gap used to get a black coastline edge, which
  made the grey look). Tiny islets only show once zoomed in far enough to
  see them as islands rather than dots.
- The foreign side fills in faster: OpenStreetMap is asked once for every
  2 x 2 chart blocks instead of twice per block, the downloads run while
  other blocks are being built, building a block takes about a third of
  the time it did, and the blocks nearest the middle of the screen are
  built first.
- While a chart tile is still loading, the map underneath now shows
  through instead of a white square.
- Chart blocks outside Finland are built again the next time you look at
  them (once), to get the new look.

## 0.17.1

- Drawn chart: leading lines are now dashed through their marks and on out
  to sea, and solid only where they are the fairway, as the key draws them
  ("firm line is fairway"). The red bearing sits beside the solid part.
- Spar buoys and ice buoys can now lean, as on the paper chart, to keep
  clear of each other and of the fairway line. They lean at most 50° from
  upright, and each one keeps its lean at every zoom level.
- The chart is recut from what's already on the NAS. Nothing is downloaded
  again.

## 0.17.0

- Drawn chart: every sea mark now follows Traficom's symbol key
  (merkkienselitys), on the Finnish and the foreign side alike.
- Leading lines are dashed behind the front mark and solid from it out to
  sea, with the bearing in red beside them ("356,9° — 176,9°"). Leading
  lights only show their yellow flare along the line, with no sector arcs.
- Sector lights: thin coloured arcs, dotted sector limits and the colour
  letters outside the arc. A narrow white sector is a yellow wedge.
- Directional lights get a flare and a solid black line along the beam,
  with its bearing in red.
- A lighthouse is a black six-pointed star with a ring in its light's
  colour up close. A racon on it is written under the light's character.
- Spars, buoys, edge marks, leading beacons, cairns, beacon towers and radar
  marks are redrawn to the key's shapes and sizes. Rocks, wrecks, foul
  ground, the pilot station, anchorages, pipelines, the boat-route band and
  draught figures were also touched up.
- The chart is recut from what's already on the NAS. Nothing is downloaded
  again.

## 0.16.6

- Drawn chart: the depth contours added in 0.16.5 are gone again. They ran
  along fairway edges where the paper chart has no line, so contours now end
  where Traficom's data ends them, as before. Chart blocks saved by 0.16.5 are
  downloaded again in the background; until a block is, it can still show
  the extra lines.
- Island names showing ahead of lake names (from 0.16.5) stays.

## 0.16.5

- Drawn chart: depth contours no longer stop suddenly. Where the official
  data leaves a contour out (often the 20 m line, where depth areas from
  different chart scales meet), it's now drawn from the edge between the
  depth areas. The chart already on the NAS is fixed in place after the
  update, without downloading it again.
- Drawn chart: island names show sooner. A lake or marsh on an island (like
  Träsket on Stora Träskö) no longer takes the island's label; its name only
  shows from zoom 15.
- Zoomed-out chart checked against long-press samples: shallows and islands
  are all there at zoom 8 to 12. The white squares while panning are tiles
  still loading.

## 0.16.4

- Settings › Troubleshooting: "Save chart tile on long press". With it on, a
  long press on the drawn chart saves what the chart has there (the tiles at
  zoom 8 to 12 and the depth areas under the spot) as a file in Home
  Assistant's Media folder, under ferry_watch › chart-samples, with a download
  link. It's for sending in when the chart is drawn wrong somewhere, such as
  shallows and islands missing when zoomed out. The last 10 files are kept.

## 0.16.3

- Drawn chart: no more tan "land" out in the open sea. Out by the sea border
  south of Porkkala and Helsinki, the Finnish waters beyond Traficom's depth
  data are now drawn as open water (only islands there are land), and dredged
  and unsurveyed areas are water too instead of land with a coastline round
  them, from zoom 8 on.
- A dredged area is coloured by the depth it is dredged to, with a dashed
  limit; an unsurveyed area is white with thin blue lines and a dashed black
  limit, as in Traficom's symbol key.
- The routeing part of the chart is downloaded once more, in the background,
  to pick up dredged depths.

## 0.16.2

- Settings: chart problems name only the service, so the long web address
  no longer makes the menu scroll sideways.

## 0.16.1

- Chart download no longer stalls for hours when the Land Survey service
  doesn't answer: after a timeout its layers are skipped for 15 minutes and
  fetched again later, so the Traficom chart keeps downloading.
- Swedish and Estonian side: reads EMODnet's depth model even though it comes
  without a georeference ("no georeference").
- Faulty lights and buoys load again (Digitraffic refused a parameter).

## 0.16.0

- **Swedish and Estonian side of the drawn chart**, in the same style as the
  Finnish side with no visible seam: depth areas and contours from EMODnet
  Bathymetry, coastline, buoys, beacons, lights with sectors and characters,
  traffic separation lanes, leading lines, rocks, wrecks and names from
  OpenStreetMap / OpenSeaMap. Finnish data always wins where both exist.
  Less detailed than the Finnish side (no soundings, fairway areas or land
  detail abroad).
- Settings → "Swedish and Estonian side" turns it off to save about 40 MB of
  memory.

## 0.15.0

- **Drawn chart closer to the paper chart** (Sailmate):
  - names in mixed case like the paper chart: towns upright serif, islands
    and land upright, waters sloping; larger; long names hyphenated and
    Finnish and Swedish names stacked;
  - rock symbols as on the paper chart (under water, at the surface, above
    water, rock clusters with one sign each);
  - larger buildings and mast heights; leading-mark boards along their line;
  - submarine cables (magenta wavy line) and pipelines;
  - soundings spaced so they don't run together, and no longer cut in half at
    tile edges;
  - zoomed out, no more thin lines or channels across land at area edges.
- The watch zones are drawn as outlines only, so they no longer tint the
  chart around Porkkala.

## 0.14.1

- Chart download: a dropped connection ("Connection reset by peer") is now
  asked again twice before an area counts as failed.
- The download no longer stalls when one part of an area fails: it moves on
  to the next area, tries the failed one again an hour later, and only pauses
  when several areas fail in a row. Settings shows when the last area
  finished and how many are waiting for another try.

## 0.14.0

- **Ship card on phones** is now a sheet: drag it down to a small banner with
  the ship's name and picture, tap the banner to open it again. "Show whole
  track" folds it down by itself so the track is visible.
- **Track playback** like MarineTraffic: play the selected ship's voyage or a
  passage from Stats, with a time slider, speeds from ×60 to ×3600 and the
  track coloured by speed.
- **Aircraft history**: rescue, police and Border Guard flights are now stored
  while the aircraft switch is on. A new view shows the last 24 h, 7 days,
  30 days or year as glowing lines or a heat map, with a time-lapse and a tap
  on any flight for its times, altitude and distance.
- A tapped aircraft now shows its whole flight as a thick line coloured by
  altitude.
- **Weather per passage**: each passage stores the wind at Mäkiluoto (speed,
  gusts, direction), the water temperature and, December to April, sea ice
  at Porkkala (FMI ice thickness and the Copernicus ice chart). Stats shows it
  on each passage and in a new Weather section comparing inner and outer
  route by wind strength, wind direction and ice. Tap a calendar day to list
  its passages.
- Sailings on the outer route are now counted when a ship crosses Porkkala's
  longitude without taking the inner route, so the comparison has both sides.
  They don't send alerts.

## 0.13.0

- **Drawn chart, closer to the paper chart**: labels are now placed across the
  whole screen so names, light characters and depth figures no longer sit on
  top of each other; paper-chart buoys, beacons and bold light flares; major
  lights' characters from zoom 10; heritage names only when zoomed in.
- **Traffic separation schemes** (lanes with direction arrows, separation
  zones and lines, precautionary areas, deep-water routes), pilot boarding
  places, radio calling-in points, VTS limits and water traffic signs.
- **Land detail** with the Land Survey key: height curves, lakes, roads,
  railways, buildings, masts, chimneys and wind turbines.
- The drawn chart now works zoomed out (from zoom 8) and along the whole
  Finnish coast, Gulf of Bothnia and Archipelago Sea included.
- Fixed the black areas over the sea in the zoomed-out raster chart.
- **Route tool** (ruler button): tap to measure and plan routes in nautical
  miles with bearings and ETA, save them, and **Auto** to plan along the
  marked fairways for your draught. For planning only, not navigation.
- **Weather stations**: live wind from all FMI coastal stations on the map,
  with gusts, temperature and a 24 h graph.
- **Harbours** from OpenStreetMap with their services.
- Uses less memory: smaller chart caches and download pages, parsed chart
  data released after 5 minutes idle.

## 0.12.0

- **Drawn chart restyled** to look like Traficom's scanned chart: depth tints
  and a crisp coastline, dotted 3 m and dashed 6 m contours, deep-water routes
  in grey with the green route band, draughts like "(9,0)", red leading-line
  bearings, black aid silhouettes with topmarks, light flares and sectors,
  light characters such as "Fl(2)WRG.10s", speed limits and restricted areas,
  and chart-style names.
- **Wrecks and coastal heritage** from Museovirasto's registers: wrecks and
  underwater sites, plus bunkers, trenches and gun positions on the coast and
  islands (from zoom 13). Tap one for its dating and a link to the register.
  hylyt.net isn't open data, so it isn't used.
- **Next passage**: each ferry's chip and card show when it reaches the
  Porkkala lines and how often it has taken the inner route lately; there is
  also a `sensor.ferry_watch_next_passage`.
- **Sea conditions**: wind, gusts, visibility, sea temperature and sunset from
  FMI in a pill under the top bar, and in the alert text.
- **You are here**: your phone's position on the map and the distance to each
  ferry.
- **Other ships** nearby (off by default), **faulty lights and buoys** on the
  chart, and new groups: Eckerö Line, Suomenlinna ferries, cruise ships,
  pilot boats and tugs.
- Menu reorganised into Ships, On the map, Stats and Settings, with the memory
  in use shown under Settings. Better layout on phones.
- Much less memory for the drawn chart: chart data is stored compactly with
  three levels of detail, so the worst case dropped from about 1 GB to under
  80 MB. Existing chart files are converted once on first use.

## 0.11.3

- The ship cards along the bottom respond to a click anywhere on them. They
  were rebuilt on every position report, so a click often landed on a card
  that had just been replaced.

## 0.11.2

- Drawn chart: no more "Map data not yet available" around the chart. Esri's
  ocean map has no detail past zoom 10 in the Baltic, so the ordinary map
  takes over from zoom 11, and it shows faintly through the land for roads
  and towns.
- Fewer names until you zoom in: towns from zoom 11, islands from 12, bays and
  sea areas from 13, other land names only from 15. Zoomed out (zoom 11) only
  lit marks are shown, as on overview charts.

## 0.11.1

- Drawn chart: leaves out railway-station style names such as
  "HANKO, POHJOINEN" that aren't chart names.

## 0.11.0

- New **Official** chart style: Traficom's electronic chart from its S-57 view
  service, with everything the official chart has (rocks, wrecks, names,
  cables, light descriptions), seamless and free (CC BY 4.0).
- Drawn chart: rocks (underwater +, awash, above water), rock clusters and
  wrecks, and island, place and water names, once you paste a free Land
  Survey API key into menu → Ships → Chart. Light descriptions (e.g.
  "Iso WRG 4s") next to lights, and piers and breakwaters.
- Drawn chart symbols closer to Traficom's charts: starboard spar buoys end in
  a point, light flares point south-east, lighthouses are black stars and
  lights black dots.
- Tapping a ship's track shows the speed in knots only.

## 0.10.0

- **Keep chart on the NAS** (menu → Ships → Chart, on by default): downloads the
  drawn chart of the whole Gulf of Finland once in the background, one area at a
  time (385 areas, Hanko to the eastern border), with progress shown in the
  menu. After that every area opens without waiting for a download, and the data
  is refreshed monthly. Switch it off to download only what you look at.

## 0.9.2

- Fixes the panel (and sometimes Home Assistant itself) spinning forever on the
  drawn chart. Chart requests used to wait up to half a minute while an area's
  data downloaded, and a browser only opens a few connections at once, so
  everything else queued behind them. Now they answer at once, the chart fills
  in as each area arrives, and "Downloading chart data…" shows meanwhile.
- Areas are smaller (about 10 km) and download one at a time, data is parsed
  off the web server's thread, each download is capped at 20 MB, areas far
  from Finnish waters aren't downloaded at all, and an area the map has moved
  away from is skipped. The drawn chart starts at zoom 10 (the overview chart
  covers wider views).

## 0.9.1

- The drawn chart keeps at most 6 areas' data in memory (was 12), to stay light
  on RAM; others are read back from the NAS's disk when needed.

## 0.9.0

- New drawn chart, like the Luotsi app: the add-on draws the chart itself from
  Traficom's depth data and Väylävirasto's fairway data, so it looks the same
  everywhere, with no scanned sheet edges or inset boxes. Land is pale yellow,
  shallow water in three blues (0–3, 3–6, 6–10 m), deeper water white, with
  depth contours, soundings, fairway lines with their draught, fairway areas,
  leading lines, buoys and beacons in their IALA colours with topmarks, lights
  with their magenta flare, and coloured light sectors.
- Tap a buoy, beacon or light on the drawn chart to see its name and type.
- **Drawn / Scanned** under the map buttons switches between the new chart and
  Traficom's scanned chart.

## 0.8.0

- Tap a ship and its voyage track is coloured by speed, from purple (stopped)
  through blue, green and amber to red (25 kn and over), with a scale and the
  top speed on the card. Tap the track to see the speed and time at that spot.
- Rescue aircraft popups now show a photo of the aircraft (from
  Planespotters.net, credited and linked), its type in plain words, operator,
  owner, year built, altitude, speed in knots and km/h, whether it's climbing
  or descending, any emergency, and a link to follow it on adsb.fi.

## 0.7.1

- Chart view no longer shows two sets of buoys in Finnish waters: OpenSeaMap's
  sea marks now appear only beyond them, where Traficom's chart doesn't reach.
- Beyond Finnish waters the chart view shows Esri's ocean map with depth
  shading, toned to sit next to Traficom's chart. Sweden and Estonia don't
  publish free charts.

## 0.7.0

- Stats can be grouped by years, months, weeks, weekdays or hours, with the
  busiest one named under the chart. Tap a bar to see just that period.
- Tap a month to get a calendar of it: each day shows a dot per inner-route
  passage in the ship's colour; tap a day to see that day's passages.

## 0.6.6

- Alerts switch per ship in the Ships tab. The four ferries alert; ships you
  add later are tracked and counted but don't alert unless you switch it on.
  Fleet, followed and rescue ships never alert.

## 0.6.5

- Chart showed only chart series A (east of Helsinki). It now stacks
  Traficom's overview charts with all chart series, so the whole coast is
  covered. The chart tiles are fetched again once after this update.
- A badge under the top bar shows when rescue aircraft are in the air ("FinnHEMS
  10 in the air", "2 helicopters in the air"); tap it to zoom to them.

## 0.6.4

- Faster chart: nautical chart and sea mark tiles now come through the add-on,
  which keeps a copy on the NAS (up to 300 MB, refreshed monthly). The first
  view of an area is as slow as before; after that it loads quickly on every
  device.

## 0.6.3

- Ships moored in port no longer show as "Last seen 4 h ago": moored ships
  often send few or no new AIS positions, so a ship stopped at a known port
  shows "In port in Helsinki since 10:31" and only counts as out of contact
  after a day.

## 0.6.2

- Chart: the nautical chart flashed and was then covered by the normal map; the
  chart now stays on top of it. Place names in the satellite view now show
  above the imagery too.

## 0.6.1

- After an update, phones could keep running the old panel from their cache
  (for example still showing "API key required" on the map). The panel's
  files now carry the version number, so an update always loads the new ones.

## 0.6.0

- Rescue and coast guard fleet: Finnish ships that report themselves as search
  and rescue, Border Guard (law enforcement) or military in AIS. Navy ships
  mostly keep AIS off, so few of them appear.
- Icebreakers fleet: Urho, Sisu, Otso, Kontio, Voima, Polaris, Fennica, Nordica.
- Rescue aircraft: FinnHEMS, Border Guard and police helicopters and Border
  Guard planes from adsb.fi, with a 10-minute trail. Fetched every 10 seconds
  only while the switch is on and the map is open; nothing is stored.
- These three start switched off; turn them on in the Fleets tab.

## 0.5.0

- Map and Chart showed "API key required": CARTO's map tiles now need a key, so
  the map uses Esri's free tiles (the same service as the satellite view). The
  alert picture uses them too.
- Finferries fleet, including the Utö route ferries (Utö, Kökar, Tuuli).
- Follow any ship: search under Add a ship and choose Follow to show it on the
  map with its latest trip, without alerts or stats.
- Fleet and followed ships get a photo from Wikipedia (English, Finnish or
  Swedish) when there is one; you can also set your own.
- Tapping one of your ships shows its inner-route numbers: this month, this
  year, the inner-route share, the last inner passage and the usual times.
- The menu shows which chart layer is in use.

## 0.4.2

- Tapping an alert opened a "404: Not Found" page; it now opens the Ferry Watch panel.

## 0.4.1

- Area editor: draw an inner-route line at each end of the inner route; the
  outer-route line is gone (no line crossed means the outer route).

## 0.4.0

- Fleets tab in the menu: Tallink Silja, Viking Line and Finnlines ships on the
  map as smaller markers with their current voyage, each fleet with its own
  on/off switch. Tap a fleet ship for its card and track, or add it to your
  ships to get alerts and stats for it too.
- Fleet membership is worked out daily from Digitraffic's vessel list by name,
  so new ships appear by themselves.
- Fleet ships are stored more sparsely (every minute while moving) and only
  for 3 days, which is enough for their current voyage.

## 0.3.0

- Stats tab in the menu: inner-route passages per month as a chart, and per
  ship the count towards Helsinki and towards Stockholm, the usual time of
  day, and the inner-route share when outer-route lines are drawn. Tap a month
  to see it on its own; pick another year once there is one.
- Recent passages moved to the Stats tab; tap one to replay its track on the
  map (an hour either side, with a dot every 10 minutes).
- New `sensor.ferry_watch_last_inner_passage` and a `ferry_watch_passage`
  event for every passage, for your own automations.
- The "no ship data" warning is only sent between 06:00 and 21:00.
- Download all passages as a CSV file.
- Passages of a removed ship stay in the stats, and move with a ship whose
  MMSI changes.

## 0.2.0

- Area editor: draw inner-route lines, outer-route lines, your own areas and
  inner-route areas on the map, and drag their points to adjust them. Your old
  inner-route box and coastal area are copied in on first start.
- Inner-route alerts to your phone, with a map picture of the ship and its
  track, the direction (towards Helsinki or towards Stockholm) and when it
  passes nearest you. Tapping the alert opens the panel on that ship.
- Alerts only while your phone is in your area; Ferry Watch asks the phone for
  a fresh location when the last one is old.
- Warning when ship data stops for 30 minutes.
- Recent passages list and a test notification button in the ships list.

## 0.1.1

- Street map now uses CARTO tiles; OpenStreetMap's own servers block embedded panels ("Access blocked").
- Ship destinations sent as port codes are shown as names, e.g. "route Stockholm – Mariehamn – Helsinki".

## 0.1.0

- First version: live map of the four inner-route ferries, tracks since last
  port, map/satellite/chart layers, ship photos, ship list, and
  `device_tracker` entities in Home Assistant.
