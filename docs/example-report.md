# Problem Report - bike repair shops (made-up example)

> **This is a made-up example.** It shows what a report looks like, not what people think. The posts, the subreddits
> and the texts about each problem are [written by hand](../tools/example_data.yaml). The filtering, the clusters, the
> scores, the trends and the order come from a real run.

Run `20261223T122257-621d0df1` | generated 2026-12-23T12:23Z | LLM cost $0.0000 (cap $5.00) | seed 42

> **Method note / assumptions.** Frequency in forum text is a proxy for how
> widespread a problem is (forum users are not the whole market); engagement +
> emotional intensity is a proxy for pain. This report is a qualified
> hypothesis ranking for discovery and prioritization — not proof of market
> demand or willingness to pay. "Who" is based solely on self-disclosed
> context in quotes, never inferred demographics. All quotes are pseudonymized.


## 1. Customers cannot see if their repair is done

**Score 0.6609** | frequency 13 posts | severity 0.4088 | trend rising | confidence high

Shops get many calls and messages from customers who want to know if the bike is ready. Somebody has to stop working, look it up and answer. Finished bikes stand unclaimed when a message is forgotten.

- **Who (self-disclosed):** Small repair shops, among them one with two mechanics and one that fixes around 30 bikes a week
- **Why / root cause:** The status lives on a whiteboard or a paper slip inside the shop. Updates are sent by hand, one customer at a time.
- **Why painful:** Mechanics are interrupted in the middle of a job. One shop says it loses about an hour a day.
- **Solvable by software:** yes: a status page, or one automatic message when the bike is done
- **Source subreddits:** r/example_bikeshops, r/example_mechanics

**Representative quotes (pseudonymized):**

> [r/example_bikeshops] Customers show up before the bike is done. People can't see where their repair is, so they drive over and get annoyed that the bike isn't ready. I wish there was a simple status page they could open on their phone.
>
> [r/example_bikeshops] Our mechanics hate the phone. They get pulled away from the stand to look up whether a repair is done. We lose maybe an hour a day to status calls. Does anyone know a way to let customers check it themselves?
>
> [r/example_mechanics] Answering the same status question in four places. Customers ask if the bike is ready by phone, text, mail and Instagram. I can't keep track of who got an answer and who is still waiting for a status update.
>
> [r/example_bikeshops] The repair was late and nobody told the customer. The bike was delayed a week and the owner found out by calling us, angry. There is no easy way for me to tell everybody who is waiting that their repair is late.
>
> [r/example_bikeshops] Stopped in the middle of a wheel build four times today. Every call was somebody asking if their bike was finished. It is frustrating to lose count of the spokes just to say not yet. How do you manage status questions from customers?
>

## 2. Repair prices are guessed or worked out by hand

**Score 0.55** | frequency 7 posts | severity 0.5206 | trend falling | confidence medium

Estimates are made at the counter or after closing, from price lists that are old. Labour is forgotten, and two mechanics can give different prices for the same job.

- **Who (self-disclosed):** unknown
- **Why / root cause:** The price list is old or hard to find, and the quote is given on paper or by phone, so nobody can look it up later.
- **Why painful:** Shops work for free when the guess is too low, and they argue about the price at pickup.
- **Solvable by software:** yes: a small tool that adds parts and labour and saves the customer's answer
- **Source subreddits:** r/example_bikeshops, r/example_mechanics

**Representative quotes (pseudonymized):**

> [r/example_bikeshops] Found more problems after I gave the quote. You open the hub and it is worse than you thought. I have to manually write a new estimate and get a yes for the higher price, and half the time I can't get an answer.
>
> [r/example_mechanics] Writing quotes in the evening. I have six price estimates to write after closing. I manually look up what everything costs and type each quote in a document. It is frustrating when nobody answers.
>
> [r/example_bikeshops] Guessing the price at the counter. The customer asks for an estimate and I guess, because it is tedious to add up parts and labour. My quote is too low almost every time. How do you handle price estimates?
>
> [r/example_bikeshops] The customer said yes to the estimate and then no. We had agreed on the price on the phone, and there is no way to prove it. I need a better way to get a written yes on a quote before the work starts.
>
> [r/example_mechanics] Quote tools are made for car garages. I tried one and it wanted a registration number and a mileage. I wish there was something small that adds parts and labour and gives me one price estimate to show the customer.
>

## 3. Parts have to be found and ordered on several supplier sites

**Score 0.4855** | frequency 10 posts | severity 0.4259 | trend stable | confidence medium

Every supplier has its own login, stock and prices. Shops compare them by hand, copy part numbers and keep their own stock in a spreadsheet that is often wrong.

- **Who (self-disclosed):** Shops that order from three or more suppliers
- **Why / root cause:** There is no shared catalogue, and nobody updates the stock list in the middle of a repair.
- **Why painful:** Bikes wait for parts, opened parts cannot be sent back, and old prices mean selling at a loss.
- **Solvable by software:** partly: a search across suppliers needs access to their stock and prices
- **Source subreddits:** r/example_bikeshops, r/example_mechanics

**Representative quotes (pseudonymized):**

> [r/example_mechanics] Does anyone know a way to sync supplier stock? The supplier site says in stock, I order the part, and three days later the order is cancelled because it was gone. It is frustrating that the stock numbers can't be trusted.
>
> [r/example_bikeshops] Ordered the wrong bottom bracket again. There are too many standards, and the supplier catalogues don't show which parts fit which frame. I can't send the part back once it is opened. Why is there no simple way to check before I order?
>
> [r/example_bikeshops] How do you track parts that are on order? I have parts coming from three suppliers, and the delivery dates sit in three inboxes. I can't see in one place what is ordered and what is already in stock on the shelf.
>
> [r/example_bikeshops] Need a simple list of parts to reorder. Big stock systems want a barcode on every bolt. I just need a simple way to know when inner tubes and brake cables are about to run out, so that I can order from the supplier in time.
>
> [r/example_bikeshops] Four supplier sites open to find one chain. Each supplier has its own login, its own stock and its own prices. I have to manually compare the parts for every order. Is there any tool that searches all the suppliers at once?
>

## 4. Bookings come in from many places and collide

**Score 0.408** | frequency 9 posts | severity 0.3936 | trend stable | confidence high

Appointments arrive by phone, message, mail and at the counter. They are copied by hand into one calendar, which leads to double bookings and uneven weeks.

- **Who (self-disclosed):** Shops with one or two mechanics
- **Why / root cause:** The calendar does not know how long a job takes, or that two big jobs cannot share a stand. The booking apps that were tried are made for other trades.
- **Why painful:** Mornings are lost to customers who never come, and one sick day means calling every customer.
- **Solvable by software:** yes: online booking where the type of repair decides how long the slot is
- **Source subreddits:** r/example_bikeshops, r/example_mechanics

**Representative quotes (pseudonymized):**

> [r/example_bikeshops] Moving appointments takes longer than the repair. One sick day and I have to manually call eleven people to move their bookings. It is tedious, and I always miss somebody who then stands outside a closed shop at the booked time.
>
> [r/example_mechanics] How do you manage service appointments in the spring? We are booked three weeks ahead and I struggle to see how many appointments fit in one day. A puncture takes ten minutes and an overhaul takes four hours, but my calendar treats every booking the same.
>
> [r/example_mechanics] Looking for a booking tool that shows how full the week is. I keep saying yes to new appointments and then work until nine. I need a better way to see how many hours are already booked in the calendar before I promise a time.
>
> [r/example_bikeshops] Appointments for two mechanics and one stand. We can't do two big jobs at the same time, but the booking calendar doesn't show that. We end up with three overhauls booked on one day and no appointments the next.
>
> [r/example_mechanics] Customers want to book a time at midnight. I wake up to messages asking for an appointment, and we go back and forth for two days before we agree on a slot. Is there a way to let them see my calendar and book a free time?
>
