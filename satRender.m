function satRender(collection, altitude, total_sat, total_plane, inclination, phase, constellation_type, postfix, startTime, stopTime, sampleTime)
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

if nargin == 0
    collection = "4*10";
    altitude = 550;
    total_plane = 4;            % km
    total_sat = 10 * total_plane;
    inclination = 53;
    phase = 0;

    constellation_type = 'WalkerDelta';
    postfix = '24hr';

    startTime = datetime(2026,12,1,0,0,0);
    stopTime = datetime(2026,12,2,0,0,0);
    sampleTime = 60;
end

sc = satelliteScenario(startTime,stopTime,sampleTime);
satelliteScenarioViewer(sc);

RE = 6371; % earth radius (km)

% sat = satellite(sc,strcat(name,".tle"));
if strcmp(constellation_type, 'WalkerDelta')
    sat = walkerDelta(sc, (RE + altitude) * 1000, inclination, total_sat, total_plane, phase, Name="Sat");
elseif strcmp(constellation_type, 'WalkerStar')
    sat = walkerStar(sc, (RE + altitude) * 1000, inclination, total_sat, total_plane, phase, Name="Sat");
end

folder = sprintf("%s_%s_%dkm_%d_%s_s%d", collection, constellation_type, altitude, total_sat, postfix, sampleTime);
folder = regexprep(folder, '[<>:"/\\|?*]', '_');

if ~ exist(folder, 'dir')
    mkdir(folder)
end

c = 0;
for t = startTime:seconds(sampleTime):stopTime
    [pos_eci, v_eci] = states(sat, t, "CoordinateFrame", "inertial");
    [pos_ecef, v_ecef] = states(sat, t, "CoordinateFrame", "ecef");

    % Export elapsed seconds so a Mininet scheduler can use this value
    % directly without parsing MATLAB datetime values.
    time_sec = round(seconds(t - startTime));

    fname = fullfile(folder, sprintf("%d.csv", c));
    fd = fopen(fname,'w');
    if fd == -1
        error('satRender:FileOpenFailed', 'Unable to open output file: %s', fname);
    end

    % states returns position in meters and velocity in meters per second.
    fprintf(fd, "time_sec,node_id,x_eci_m,y_eci_m,z_eci_m,vx_eci_mps,vy_eci_mps,vz_eci_mps,x_ecef_m,y_ecef_m,z_ecef_m,vx_ecef_mps,vy_ecef_mps,vz_ecef_mps\n");

    for i = 1:length(sat)
        fprintf(fd, "%d,%d,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f,%.6f\n", time_sec, i-1, ...
            pos_eci(1,i), pos_eci(2,i), pos_eci(3,i), v_eci(1,i), v_eci(2,i), v_eci(3,i), ...
            pos_ecef(1,i), pos_ecef(2,i), pos_ecef(3,i), v_ecef(1,i), v_ecef(2,i), v_ecef(3,i));
    end

    fclose(fd);
    c = c + 1;
end
end
% sat(i).orbitalElements