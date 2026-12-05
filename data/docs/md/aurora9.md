# Aurora-9 Lunar Habitat Operations Manual

Document AUR-OPS-9, Revision 4.2. Issued by the Selene Habitat Authority, Directorate of Surface Operations.

## 1. Purpose and Scope

This manual defines the standing operating procedures for the Aurora-9 lunar surface habitat located on the Peary Spur ridge near the lunar south pole. It applies to every crew member, visiting specialist, and ground controller who issues commands to habitat systems. Where this manual conflicts with a mission-specific directive, the mission directive prevails only if it has been countersigned by the Director of Surface Operations; otherwise this manual governs.

The manual is organized by system. Section 2 describes the habitat layout and power architecture. Section 3 covers crew roles and watch rotations. Section 4 addresses life support, including atmosphere, carbon dioxide removal, oxygen generation, water recovery, and thermal control. Section 5 governs airlock use and extravehicular activity (EVA). Section 6 covers maintenance planning. Section 7 lists emergency procedures. Sections 8 through 11 address hydroponics, consumables, communications, and crew health. Section 12 records the revision history.

All times in this manual are given in Coordinated Lunar Time (CLT). All pressures are absolute unless stated otherwise. Crew members must read this manual in full before their first watch and must acknowledge each revision by signing Form OPS-1 within 72 hours of its release.

## 2. Habitat Overview

### 2.1 Module Layout

Aurora-9 consists of six pressurized modules connected by a central node. The Command Module (CM) houses the operations console, the communications suite, and the primary computer cluster. The Hydroponics Module (HM) contains the plant growth racks and the secondary water processor. Crew Quarters A (CQ-A) and Crew Quarters B (CQ-B) each provide four private sleep stations, a galley, and a hygiene compartment. The Engineering Bay (EB) holds the thermal control pumps, the electrolysis oxygen generators, and the main power distribution panels. The Airlock Complex (AC) contains two airlocks, designated AL-1 and AL-2, and the suit maintenance workshop.

The habitat is rated for a nominal crew of eight. In a contingency, such as a delayed departure of the return vehicle, the habitat may support up to eleven occupants for no more than 21 consecutive days. Exceeding 21 days at contingency occupancy requires a formal waiver from the Selene Habitat Authority, recorded on Form OPS-14.

CQ-B is also the designated safe haven. It is fitted with an independent oxygen supply, a dedicated carbon dioxide scrubber, and radiation shielding equivalent to 40 centimeters of regolith. See Section 7.1 for safe haven activation.

### 2.2 Power Architecture

Primary electrical power is supplied by two fission surface power units, FSP-1 and FSP-2, each producing 40 kilowatts electric at full output. The units are sited 1.2 kilometers from the habitat behind a regolith berm to limit crew radiation exposure. A deployable solar array on the ridge crest provides up to 18 kilowatts of backup generation during illuminated periods. Energy storage is provided by battery bank Bank-C, with a usable capacity of 260 kilowatt-hours.

Under normal conditions the habitat draws between 31 and 38 kilowatts. If both fission units are unavailable, the crew must shed all non-essential loads within 15 minutes, as listed on the Load Shed Card LSC-2. Hydroponics lighting is classified as non-essential for the first 72 hours of a power emergency and becomes essential thereafter, because crop losses beyond that point would affect the food reserve described in Section 9.

Bank-C must not be discharged below 20 percent of its usable capacity except to keep the safe haven powered during an emergency. Deep discharges below this level shorten battery life and must be recorded on Form AR-5.

### 2.3 Data and Computing

The primary computer cluster, designated HAB-CORE, runs the habitat management software. A backup cluster in CQ-B mirrors all life support control functions and can assume command within 30 seconds of a HAB-CORE failure. Software updates uplinked from Earth are staged for at least 48 hours on the backup cluster before they may be promoted to HAB-CORE. No software update may be promoted during an EVA or while any Criticality 1 maintenance item is open.

## 3. Crew Roles and Watch Rotation

### 3.1 Roles

Each expedition assigns five standing roles. The Habitat Commander holds final authority over all habitat operations and crew safety. The Systems Engineer is responsible for power, thermal, and structural systems. The Life Support Officer (LSO) is responsible for atmosphere, water, and oxygen generation. The Medical Officer is responsible for crew health and the medical bay. The Surface Operations Lead plans and supervises all EVAs and rover traverses. One person may hold two roles, except that the Habitat Commander may not also serve as the Medical Officer.

If the Habitat Commander is incapacitated, command passes first to the Systems Engineer and then to the Life Support Officer.

### 3.2 Watch Rotation

The day is divided into three eight-hour watches named Alpha (0000 to 0800 CLT), Bravo (0800 to 1600 CLT), and Cygnus (1600 to 2400 CLT). At least two crew members must be awake and on watch at all times. Watch handover requires a verbal briefing at the operations console and an entry in the electronic logbook.

There is one exception to the two-person watch rule. During a quiet period declared by the Habitat Commander, a single crew member may stand watch alone for no more than four hours, provided that person holds Level 3 watch certification and that no EVA, docking, or hazardous maintenance is scheduled during that time.

### 3.3 Certification Levels

Watch certification has three levels. Level 1 permits monitoring only. Level 2 permits the watchstander to acknowledge alarms and execute routine procedures. Level 3 permits the watchstander to execute emergency procedures without first consulting another crew member. Level 3 certification must be renewed every 180 days through a simulator assessment.

## 4. Life Support Systems

### 4.1 Cabin Atmosphere

The cabin atmosphere is maintained at a nominal total pressure of 70.3 kilopascals with an oxygen fraction of 26.5 percent. The allowable pressure band is 68.0 to 72.5 kilopascals. If the oxygen fraction rises above 30 percent, the LSO must suspend all hot work, including soldering and grinding, because of the elevated fire risk. Relative humidity is held between 35 and 60 percent.

Cabin pressure relief is provided by relief valve PV-17, which vents to vacuum if cabin pressure exceeds the upper limit of the allowable band. A pressure reading below 62 kilopascals is treated as a depressurization emergency; see Section 7.1.

### 4.2 Carbon Dioxide Removal

Carbon dioxide is removed by two regenerable scrubber assemblies, designated CRA-1 and CRA-2, located in the Engineering Bay. Each assembly contains two zeolite beds that alternate between absorbing and desorbing. Only one assembly needs to run to support a crew of eight; the second is held in hot standby.

Scrubber beds must be replaced after 1,200 operating hours or after any exposure to liquid water, whichever comes first. Bed replacement is a two-person task and must be logged on Form MX-12.

Carbon dioxide levels vary during the day with crew activity, exercise, and cooking. Typical daily variation and the caution alarm threshold are plotted in Figure 2. When the caution alarm sounds, the LSO must confirm that the standby scrubber has started and must reduce crew exercise until levels fall below the threshold.

![Figure 2: Cabin carbon dioxide partial pressure over a typical 24-hour cycle.](../figures/aurora9_fig2.png)

### 4.3 Oxygen Generation

Oxygen is produced by water electrolysis in four oxygen generation units, OGS-1 through OGS-4, located in the Engineering Bay. Hydrogen produced as a by-product is routed to the methanation reactor. Measured output for each unit during the most recent calibration campaign is shown in Figure 1. A unit whose output falls more than 25 percent below its rated capacity must be scheduled for electrode replacement.

The crew consumes roughly 0.84 kilograms of oxygen per person per day. The LSO must maintain a reserve of compressed oxygen sufficient for at least 30 days at nominal crew size, stored in high-pressure tanks in the Airlock Complex.

![Figure 1: Oxygen generation output by electrolysis unit, most recent calibration campaign.](../figures/aurora9_fig1.png)

### 4.4 Water Recovery

The water recovery system reclaims moisture from cabin humidity condensate, hygiene water, and urine. The system recovers 93 percent of the water it processes. The potable water reserve must never fall below 1,800 liters.

If the potable reserve falls below 1,800 liters, the LSO must declare Water Conservation Mode WCM-2. Under WCM-2, showers are replaced with sponge baths, laundry is suspended, and hydroponics irrigation is reduced by one third. Water Conservation Mode WCM-2 may be lifted only after the reserve has stayed above 2,100 liters for 72 consecutive hours. A deeper level, WCM-3, is declared below 1,200 liters and requires notification of the Selene Habitat Authority within one hour.

Water samples must be tested for microbial contamination every seven days. A positive result requires the affected loop to be isolated using water isolation valve WV-08 until a retest is negative.

### 4.5 Thermal Control

Waste heat is rejected through an external ammonia loop connected to radiator panels on the habitat roof, and through an internal water coolant loop. The two loops exchange heat in the interface heat exchanger in the Engineering Bay.

Valve LS-204 is the primary isolation valve for the internal coolant loop, and valve LS-311 is the coolant bypass valve. Valve LS-204 must never be closed while FSP-1 is operating above 10 percent output. The only exception is an emergency shutdown authorized by the Habitat Commander under Procedure EP-6, described in Section 7.5. Closing LS-204 outside that procedure can cause the interface heat exchanger to freeze within minutes.

Service intervals and torque settings for the habitat's critical valves, including LS-204 and LS-311, are given in Figure 4. Any valve that exceeds its service interval by more than 10 percent must be reported on Form AR-5 as an anomaly.

![Figure 4: Service intervals and torque settings for critical valves.](../figures/aurora9_fig4.png)

### 4.6 Trace Contaminant Monitoring

A mass spectrometer in the Command Module samples cabin air from each module once every 20 minutes. It tracks ammonia, carbon monoxide, formaldehyde, and volatile organic compounds released by adhesives and plastics. Any new equipment brought into the habitat must complete 48 hours of off-gassing in the Airlock Complex before it is moved into a crewed module. Charcoal filters in the trace contaminant control unit are replaced every 60 days, or sooner if the formaldehyde reading exceeds its limit on three consecutive samples.

## 5. Airlock Operations and Extravehicular Activity

### 5.1 Airlock Cycling

Each airlock is cycled from the control panel inside the Airlock Complex. The egress sequence, including the intermediate hold pressure and the leak check, is shown in Figure 3. The ingress sequence is the reverse of the egress sequence, except that the leak check is omitted when returning crew report a suit anomaly, so that they can be repressurized without delay.

Only one airlock may be depressurized at a time. AL-2 is reserved for dusty returns from regolith work and must be vacuumed before it is repressurized.

![Figure 3: Airlock egress sequence.](../figures/aurora9_fig3.png)

### 5.2 EVA Rules

An EVA requires at least two suited crew members outside and one crew member inside monitoring from the Airlock Complex. The maximum planned EVA duration is seven hours, measured from the start of depressurization to the start of repressurization. EVAs must not start later than 1300 CLT so that they are complete before the Cygnus watch handover.

EVA is prohibited when the space weather service has issued a solar particle event warning at level S3 or higher. A contingency EVA to restore power or thermal control may be conducted at level S3, but only with the approval of both the Habitat Commander and the flight surgeon on Earth, and it is limited to 90 minutes. No EVA of any kind is permitted at level S4 or higher.

### 5.3 Suit Maintenance

The habitat carries six SX-4 surface suits. After every five EVAs, each suit's gloves must be inspected for cuts and abrasion and the inspection recorded on Form EV-9. A glove with any cut deeper than 0.5 millimeters must be retired. Suit batteries must be recharged to at least 95 percent before any EVA.

### 5.4 Dust Control

Lunar regolith is abrasive and electrostatically charged. Returning crew must brush down suits in the airlock for at least five minutes before repressurization. The airlock HEPA filters must be replaced every 30 EVAs.

### 5.5 Rover Traverses

The pressurized rover Wayfarer may travel no farther than 12 kilometers from the habitat, which is the distance two suited crew members could walk back in an emergency. Traverses beyond 12 kilometers require a second rover to accompany Wayfarer. The rover must carry consumables for twice the planned traverse duration plus 24 hours. Before each traverse, the Surface Operations Lead files a route plan on Form EV-3 that lists waypoints, planned stops, and the latest permitted return time.

## 6. Maintenance Planning

### 6.1 Work Orders

All scheduled and corrective maintenance is tracked through work orders submitted on Form MX-12. Each work order must name the responsible crew member, the system affected, the criticality classification, and the planned completion date. Completed work orders are reviewed by the Systems Engineer during the weekly maintenance review held every Thursday during the Bravo watch.

### 6.2 Criticality Classes

Maintenance items are assigned one of three criticality classes. Criticality 1 items are those whose failure could cause loss of crew or loss of the habitat, such as pressure shell repairs and safe haven systems. Criticality 2 items could cause loss of a major system. Criticality 3 items affect comfort or efficiency only.

### 6.3 Deferral

A scheduled maintenance item may be deferred for up to 14 days with the written approval of the Systems Engineer. A second deferral requires approval of the Habitat Commander and is limited to a further 7 days. Criticality 1 items cannot be deferred under any circumstances.

### 6.4 Tools and Torque

All torque-critical fasteners must be tightened with a calibrated torque wrench from the Engineering Bay tool crib. Torque wrenches must be recalibrated every 200 uses or every 12 months, whichever comes first. The torque values for critical valves are listed in Figure 4 and must not be exceeded.

### 6.5 Spares Management

Spare parts are stored in the logistics racks of the central node and tracked by barcode. Removing a spare part without scanning it out is a reportable discrepancy. When the stock of any Criticality 1 spare falls to a single unit, the LSO must add a replacement to the manifest of the next Pelican flight.

## 7. Emergency Procedures

### 7.1 Depressurization

If cabin pressure falls below 62 kilopascals, or if a rate of loss above 0.5 kilopascals per minute is detected, the watchstander must sound the general alarm and all crew must proceed to the safe haven in CQ-B. The independent oxygen supply in CQ-B supports a full crew of eight for 96 hours. Hatches between modules close automatically when the pressure differential exceeds 3 kilopascals.

Crew must not attempt to locate a leak while pressure is still falling. Leak isolation begins only after the habitat has been sealed into compartments and the rate of loss in each compartment has been measured.

### 7.2 Fire

On detection of smoke or fire, the watchstander must sound the fire alarm, cut power to the affected module, and close that module's ventilation dampers. The habitat uses water mist extinguishers in all modules except the Engineering Bay, where carbon dioxide extinguishers must be used because of the high-voltage distribution panels. Crew must don emergency breathing masks before re-entering any module where a fire has occurred.

### 7.3 Medical Emergency and Evacuation

The Medical Officer leads all medical responses. If a crew member requires care beyond the capability of the medical bay, the Habitat Commander may order a medical evacuation. The return vehicle Tern is kept in a state of readiness that allows departure within three hours of an evacuation order. Tern can carry up to four passengers. During contingency occupancy above eight crew, a second return vehicle must be on standby in lunar orbit.

### 7.4 Ammonia Release

An ammonia leak from the external thermal loop into the cabin is indicated by the ammonia sensors in the Engineering Bay and by a strong odor. All crew must don emergency breathing masks within 60 seconds and move upwind into the Command Module. The interface heat exchanger must be isolated, which is the one situation in which LS-311 may be opened without a work order.

### 7.5 Emergency Shutdown, Procedure EP-6

Procedure EP-6 is the controlled emergency shutdown of a fission surface power unit. Only the Habitat Commander may authorize EP-6. During EP-6, the reactor output is reduced in stages, and valve LS-204 may be closed once output is confirmed below 25 percent and falling. The Systems Engineer must confirm the solar array and Bank-C are able to carry the essential loads before EP-6 begins, unless the shutdown is required to prevent imminent harm to the crew.

## 8. Hydroponics and Food Production

The Hydroponics Module grows lettuce, dwarf wheat, soybeans, and tomatoes under LED lighting. Crops supply about 22 percent of crew calories, with the remainder provided by packaged food. The lighting cycle is 16 hours on and 8 hours off, and the module is held at 24 degrees Celsius.

Any crop showing fungal growth must be bagged and removed from the module within one watch. Seeds from the Peary Spur seed vault may be used only after the previous harvest has been logged. Nutrient solution is replaced every 21 days and its acidity is checked daily during the Bravo watch.

## 9. Consumables and Resupply

The cargo lander Pelican delivers supplies every 120 days. The Life Support Officer must keep a reserve of packaged food, filters, and spare parts sufficient for at least 45 days beyond the next scheduled resupply. If a Pelican flight is delayed by more than 20 days, the crew must begin rationing according to Ration Plan RP-2, which reduces packaged food consumption by 15 percent.

Solid waste is compacted, dried, and stored in the Airlock Complex for return on the Pelican, except for food scraps, which are composted in the Hydroponics Module.

## 10. Communications and Reporting

### 10.1 Links

The habitat communicates with Earth through the relay satellite Lantern-2, with a one-way signal delay of about 2.6 seconds including relay processing. When Lantern-2 is out of view, the habitat uses its direct-to-Earth high-gain antenna, which supports voice and telemetry but not video.

### 10.2 Reports

A daily status report must be submitted on Form OPS-3 by 0600 CLT. Any anomaly, defined as an unexpected behavior of a habitat system, must be reported on Form AR-5 within two hours of discovery. Anomalies affecting Criticality 1 items must also be reported by voice to the ground flight director immediately.

### 10.3 Private Communications

Each crew member is entitled to a private video conference with family of at least 30 minutes per week, scheduled when Lantern-2 is in view. Private conferences are not recorded, but the link is suspended automatically if an emergency alarm sounds.

## 11. Crew Health

Each crew member must complete two hours of exercise per day, split between the treadmill and the resistive exercise device. The cumulative radiation dose limit is 50 millisieverts in any 30-day period and 200 millisieverts per expedition. A crew member who reaches 80 percent of either limit must be restricted from EVA until the Medical Officer approves further surface work.

Sleep periods of at least eight hours must be scheduled for each crew member every 24 hours. Medical examinations are conducted every 14 days. A crew member who reports two consecutive nights of less than five hours of sleep must be removed from the watch rotation for one full day.

## 12. Revision History

Revision 4.0 introduced Water Conservation Mode WCM-3. Revision 4.1 added the contingency EVA allowance in Section 5.2. Revision 4.2 replaced the older valve LS-198 with LS-204 as the primary coolant isolation valve and updated Figure 4 accordingly.
