function satRender(collection, altitude, total_sat, total_plane, inclination, phase, constellation_type, postfix, startTime, stopTime, sampleTime, enableViewer, fastMode)
% collection: string of the satellite operator (for naming purpose)
% altitude: integer of altitude in km
% total_sat: integer of total satellite number
% total_plane: integer of total orbit plane
% inclination: integer of inclination in degree
% phase: integer of phase in degree
% constellation_type: 'WalkerDelta' or 'WalkerStar'
% postfix: string (for naming purpose)
% startTime: datetime of start time (e.g. datetime(2024,12,1,0,0,0))
% stopTime: datetime object of stop time (e.g. datetime(2024,12,1,2,0,0))
% sampleTime: integer of time step in second
% enableViewer: logical flag to open satelliteScenarioViewer (default: false)
% fastMode: logical flag to export only ECEF positions for faster runs (default: true)

if nargin == 0
    collection = "4*10";
    altitude = 550;
    total_plane = 4;            % km
    total_sat = 10 * total_plane;
    inclination = 66;
    phase = 0;

    constellation_type = 'WalkerDelta';
    postfix = '24hr';

    startTime = datetime(2026,12,1,0,0,0);
    stopTime = datetime(2026,12,2,0,0,0);
    sampleTime = 60;
    enableViewer = false;
    fastMode = false;
end

if nargin < 12
    enableViewer = false;
end

if nargin < 13
    fastMode = false;
end

if sampleTime <= 0
    error('satRender:InvalidSampleTime', 'sampleTime must be greater than zero.');
end

if stopTime < startTime
    error('satRender:InvalidTimeRange', 'stopTime must not be earlier than startTime.');
end

sc = satelliteScenario(startTime,stopTime,sampleTime);
if enableViewer
    satelliteScenarioViewer(sc);
end

RE = 6371; % earth radius (km)

% sat = satellite(sc,strcat(name,".tle"));
if strcmp(constellation_type, 'WalkerDelta')
    sat = walkerDelta(sc, (RE + altitude) * 1000, inclination, total_sat, total_plane, phase, Name="Sat");
elseif strcmp(constellation_type, 'WalkerStar')
    sat = walkerStar(sc, (RE + altitude) * 1000, inclination, total_sat, total_plane, phase, Name="Sat");
end

outputDir = "data";
if ~isfolder(outputDir)
    mkdir(outputDir);
end
outputFile = fullfile(outputDir, "sat_node.csv");

fd = fopen(outputFile,'w');
if fd == -1
    error('satRender:FileOpenFailed', 'Unable to open output file: %s', outputFile);
end

if fastMode
    fprintf(fd, "time_sec,node_id,x_ecef_m,y_ecef_m,z_ecef_m\n");
else
    % states returns position in meters and velocity in meters per second.
    fprintf(fd, "time_sec,node_id,x_eci_m,y_eci_m,z_eci_m,vx_eci_mps,vy_eci_mps,vz_eci_mps,x_ecef_m,y_ecef_m,z_ecef_m,vx_ecef_mps,vy_ecef_mps,vz_ecef_mps\n");
end

satCount = length(sat);
nodeIds = (0:satCount-1)';
if fastMode
    lineFormat = "%d,%d,%.6f,%.6f,%.6f\n";
else
    lineFormat = "%d,%d,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f\n";
end

for t = startTime:seconds(sampleTime):stopTime
    if fastMode
        pos_ecef = states(sat, t, "CoordinateFrame", "ecef");
    else
        [pos_eci, v_eci] = states(sat, t, "CoordinateFrame", "inertial");
        [pos_ecef, v_ecef] = states(sat, t, "CoordinateFrame", "ecef");
    end

    % Export elapsed seconds so a Mininet scheduler can use this value
    % directly without parsing MATLAB datetime values.
    time_sec = round(seconds(t - startTime));

    % states may return 3-D arrays (e.g., 3 x N x 1); reshape to N x 3.
    posEcef2d = reshape(pos_ecef, 3, [])';

    timeColumn = repmat(time_sec, satCount, 1);
    if fastMode
        writeBlock = [timeColumn, nodeIds, posEcef2d]';
    else
        posEci2d = reshape(pos_eci, 3, [])';
        vEci2d = reshape(v_eci, 3, [])';
        vEcef2d = reshape(v_ecef, 3, [])';
        writeBlock = [timeColumn, nodeIds, posEci2d, vEci2d, posEcef2d, vEcef2d]';
    end
    fprintf(fd, lineFormat, writeBlock);
end

fclose(fd);
end
% sat(i).orbitalElements
