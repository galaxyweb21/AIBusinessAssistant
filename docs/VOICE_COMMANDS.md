
## Sales screen: cart drawer
- "open the cart" / "show my basket" - slides the current order open.
- "close the cart" / "hide the cart" - closes it.

## Ask for a figure
- "how many orders", "what are the sales", "how many customers" - reads that figure from the page.

## Sales screen: natural phrasing
- "give me two soap and three water" - adds several items at once (each part starts with a quantity).
- "one more water" / "another water" - adds one.
- "I want 2 of the rice", "water times three".
- "make it five", "change water to 3", "set quantity of soap to ten" - changes a line already in the cart (stock limits apply).
- "undo" / "put it back" - restores an item you just removed (works for a few seconds).

## Sort a list
- "sort by selling price highest first", "sort by name", "sort by date newest first" - reorders the rows on screen (this page only on paginated lists).

## Filter by stock status
- "show only low stock", "show only out of stock", "show only healthy" - on the inventory list.


## Responsiveness notes (Pass 45)

- A command that ran early from a settled partial no longer leaves a marker that swallows the next command after the speech engine restarts (you used to have to say it twice).
- While the app is speaking, everything you say is still ignored (the microphone can hear the speaker) except **"stop reading"/"stop speaking"/"hush"/"enough"**, which always works. The quiet moment after the app stops speaking is 0.35 s (was 0.7 s).
- If the browser never reports that speech finished (a known browser quirk), the app stops waiting after the time the text should take, instead of staying deaf.
